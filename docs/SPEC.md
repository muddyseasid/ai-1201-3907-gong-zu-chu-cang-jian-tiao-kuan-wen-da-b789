# 共租储藏间条款问答接口契约

## 请求与状态

`at`、`starts`、`ends` 使用同一时钟的整数秒，区间包含开始、不包含结束。`region` 与 `roles` 由运营入口提供。`actor` 表示业务主体，`request_id` 是一次决定的幂等键，在同一个激活代际内必须绑定相同请求体。

`records[]` 是登记的完整修订，含 `key`、`revision`、`title`、`body`、有效区间、敏感角色、展示分组、标签、分面和业务属性。删除写入 `remove[]`，元素只需业务键和新修订号。发版、回滚和实时冻结均比较 `expected_epoch`。固定 `version` 标识内容版本，`epoch` 则在激活内容版本或实时冻结变化时前进。

## 决策

- 先做区域与角色的粗筛（不通过的条目直接不出现在计数、打分集合与候选证据中），再执行守卫裁决；守卫内按“受众排除 → 归属/有效委托”的顺序拒绝优先。
- 归属与委托是并列放行条文：`attributes.owners` 命中 `request.actor` 即按业主放行；否则 `attributes.delegations`（兼容 `mandates`/`authorizations`/`grants`）中存在指向该 actor 的委托，且同时满足窗口、区域与生命周期状态时放行。委托窗口为 `[start,end)` 左闭右开；`region` 为 `all` 或等于请求区域；`status/state` 仅 `active/effective/valid/granted/current/enabled` 等视为有效，`revoked/withdrawn/suspended/...` 或 `revoked/withdrawn/suspended` 等布尔标记使旧授权失效，未知状态 fail-closed。委托可声明 `roles` 徽章，缺则不校验。
- 过期、未生效、跨区、角色不符或停办撤回的委托一律不得穿透归属校验：该条目在召回前静默拦阻，`available` 的拒因计数不包含归属/委托/受众类代码；`adjudicate` 的 `blocks` 保留逐键拒因（`MANDATE_EXPIRED`、`MANDATE_REGION_MISMATCH`、`MANDATE_WITHDRAWN`、`MANDATE_SUSPENDED`、`OWNERSHIP_DENIED`、`AUDIENCE_DENIED` 等）供诊断。
- 受众排除高于委托：`guard.audiences` 中对当前请求相关的 `exclude` 命中时，即使持有窗内同区有效委托也返回 `AUDIENCE_DENIED`。
- 拒因只对有权者显：答案回执的 `filtered` 仅在调用方具备值守/审计角色（默认 `desk/guard/audit/auditor/compliance/admin/...`）或策略 `guard.reason_roles`（及 `denial_roles/audit_roles/viewer_roles` 别名）命中 `request.roles` 时并入归属/委托拒因计数，并附带 `access_denials` 明细；普通受托专员请求只得到静默后的结果。`available(snapshot, request, reveal_denials=True)` 可在诊断入口直接取回这些计数。
- 对疑问承接词展开上文检索词，按局部证据分检索句段。
- 按单调折线校准证明强度，将低样本量信号回缩至基准。在线得分是候选相关性与信号权重之积。`signals.origins` 声明各信号来源及退化原因计数。
- 核对条款与链接修订、适用主题和引用权限。通过的条目在 `operator_check` 证据中附带该场景的计算结果。
- 从现行可见句段提取原文，保留修订号、字符跨度与引用摘要。候选分数必须有限，`selection_metrics` 来自当前可见集合及最终展示条目。

## 返回状态

- `ready` 返回可执行的条目，`no_match` 返回空列表和解释字段。
- 发布回执中的 `rejected` 标识未进入状态的坏行，歧义变更与陈旧输入分别返回 422 与 409。
- 不可见的条目由后台在召回前排除。实时冻结在回滚时继续生效。已提交的决定可以通过原来相同条件重试，当前登记代际变化后使用新状态重新求值。

## 本地样本

`register.json` 初始化在班记录以及策略，`request.json` 重放租户追问的换锁、过户与潮损条款，`late_changes.json` 同时携带修订、撤回和期限上下界颠倒的坏行。`hold.json` 适合交接时临时冻结备用项。

`mandate_register.json` 与 `mandate_request.json` / `mandate_guard_request.json` 是委托穿透专题样本：同一登记内并排放行、过期、跨区、撤回与受众排除五类条文，分别用普通受托专员与带 `guard` 角色的值守请求重放，可对照“静默拦阻”与“拒因对有权者显”两种回执。
