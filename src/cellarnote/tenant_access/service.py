from collections import Counter
from dataclasses import dataclass

from ..model import ContractError, mapping
from .contracts import Window, has_role, region_visible
from .audience import AUTHORIZATION_REASONS, compile_rules, evaluate


def validate(policy):
    return compile_rules(mapping(policy.get('guard', {}), 'guard'))


@dataclass(frozen=True)
class AccessVerdict:
    """Result of the per-row authorization adjudication.

    ``eligible`` are the rows that survive every guard; ``denials`` holds the
    operational reason counts returned by :func:`available` (live hold, validity
    window, malformed eligibility data). ``blocks`` maps each row that passed the
    coarse region/role filters but was refused by the ownership/mandate/audience
    guard to its concrete reason; those details are only disclosed to
    reason-viewer callers.
    """

    eligible: dict
    denials: dict
    blocks: dict


def adjudicate(snapshot, request):
    rules = validate(snapshot.policy)
    eligible, denials, blocks = {}, Counter(), {}
    for key, row in snapshot.rows.items():
        live = snapshot.holds.get(key, {})
        if not region_visible(row, request) or not has_role(row, request):
            # Keep restricted items out of counts, scored sets and candidate evidence.
            continue
        try:
            reason = evaluate(row, request, rules)
        except ContractError:
            reason = 'INVALID_ELIGIBILITY_DATA'
        if reason in AUTHORIZATION_REASONS:
            # 归属/委托/受众类拒因默认静默拦阻：不进入可枚举的拒因计数，
            # 仅在裁决明细里留档，供有权者（见 reason_viewer）回执展示。
            blocks[key] = reason
            continue
        if live.get('blocked'):
            reason = 'LIVE_HOLD'
        elif not Window(row['starts'], row['ends']).includes(request.at):
            reason = 'OUTSIDE_VALIDITY'
        if reason is None:
            eligible[key] = row
        else:
            denials[reason] += 1
    return AccessVerdict(eligible, dict(sorted(denials.items())), dict(sorted(blocks.items())))


def available(snapshot, request, reveal_denials=False):
    verdict = adjudicate(snapshot, request)
    denials = dict(verdict.denials)
    if reveal_denials:
        # 显式诊断入口：有权者（运维/审计脚本）可直接取到归属/委托拒因计数。
        for code, count in Counter(verdict.blocks.values()).items():
            denials[code] = denials.get(code, 0) + count
        denials = dict(sorted(denials.items()))
    return verdict.eligible, denials


def denial_total(denials):
    return sum(count for count in denials.values() if count>=0)


def eligible_revision(snapshot, request, key, revision):
    rows, _ = available(snapshot, request)
    item = rows.get(key)
    if item and item['revision'] == revision:
        return item
    return None
