> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 共租储藏间条款问答

共租储藏间客服在处理租户追问的换锁、过户与潮损条款时，需要获得仅引用生效且可见条款的续问答复。本服务包含样本登记、变更发布、查询裁决和运行回执，适合在本地进行班次重放。

## 运行演示

使用 Python 3.11。从项目根目录运行以下命令。

```sh
export PYTHONPATH=src
python3 -m cellarnote demo
python3 -m cellarnote demo --degraded
python3 -m unittest
```

第二条演示发布迟到修订、隔离坏行和撤回旧条目，输出前后决定、采用的版本和退化原因。演示使用临时目录。若环境已预置 pytest，可再运行 `pytest -q`。日常操作可用 `publish`、`hold`、`rollback`、`outcome` 和 `answer-lease` 子命令，参数接受 JSON 文件或标准输入。

### 委托穿透回放

换锁/过户检索中，持有效委托但不在文档归属名单里的受托专员，凭条文上的 `owners` 或 `delegations`（窗口左闭右开、同区、未停办撤回）放行；过期、跨区、撤回委托静默拦阻，受众排除优先于委托，拒因只对带值守/审计角色（或 `guard.reason_roles` 声明）的调用方显示。

```sh
export PYTHONPATH=src
python3 -m cellarnote --state /tmp/cellarnote-mandate publish sample_data/mandate_register.json
python3 -m cellarnote --state /tmp/cellarnote-mandate answer-lease sample_data/mandate_request.json
python3 -m cellarnote --state /tmp/cellarnote-mandate answer-lease sample_data/mandate_guard_request.json
```

专员请求只返回 `mandate-ok` 且 `filtered` 为空；带 `guard` 角色的请求在 `filtered` 与 `access_denials` 中看到过期、跨区、撤回与受众排除四类拒因。规则回归见 `tests/test_tenant_mandate.py` 与 [模块与故障回归](docs/DEPTH.md)。

## HTTP

```sh
docker compose up -d --build
curl -fsS http://127.0.0.1:18206/healthz
curl -fsS -H 'Content-Type: application/json' --data-binary @sample_data/register.json http://127.0.0.1:18206/releases
curl -fsS -H 'Content-Type: application/json' --data-binary @sample_data/request.json http://127.0.0.1:18206/answer-lease
```

`GET /routes` 列出入口。两个本地 SQLite 数据库使用 WAL，容器将状态写入专用数据卷；宿主机端口仅监听本机。HTTP 面向受信任的运营调用方，角色声明由受信任的调用方提供，服务部署在受保护的本地网络中。调用方需先核验用户身份再传入相应角色。`GET /activity` 可查看代际和当天最近的决定编号。
`POST /citation` 在当前可见权限下检查引文版本和修订号并回切原文。


- [接口契约](docs/SPEC.md)
- [模块与故障回归](docs/DEPTH.md)
