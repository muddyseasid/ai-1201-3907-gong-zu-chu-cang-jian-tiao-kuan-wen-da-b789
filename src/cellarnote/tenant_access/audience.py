from dataclasses import dataclass
from typing import Mapping

from ..model import ContractError, identifier, integer, mapping, sequence, strings
from .contracts import Window


@dataclass(frozen=True)
class Grant:
    region: str
    roles: tuple
    operation: str
    span: Window


def compile_rules(settings):
    instructions = {}
    for raw in sequence(settings.get('audiences', []), 'audiences', 80):
        rule = mapping(raw, 'audience declaration')
        code = identifier(rule.get('code'), 'audience code')
        mode = rule.get('decision')
        if mode not in ('include', 'exclude'):
            raise ContractError('BAD_AUDIENCE_DECISION')
        grant = Grant(identifier(rule.get('region','all'), 'region'), strings(rule.get('roles', []), 'roles'),
                      mode, Window.parse(rule.get('window', [0, 2**53-1])))
        instructions.setdefault(code, []).append(grant)
    return instructions


def is_relevant(grant, request):
    if grant.region != 'all' and grant.region != request.region:
        return False
    if not grant.span.includes(request.at):
        return False
    return not grant.roles or set(grant.roles).issubset(request.roles)


# ---------------------------------------------------------------------------
# 委托（mandate）：条文属性里登记的授权订单。
#
# 一条委托至少声明受托人 principal、生效窗口 window=[start,end)（左闭右开，
# 与条款有效期一致）和适用区域 region（'all' 或具体区域）。停办/撤回通过
# status/state 或 revoked/suspended 等布尔标记表达；过期由窗口判定，跨区由
# region 判定。任何无法证明仍有效的委托都按失效处理（fail-closed）。
# ---------------------------------------------------------------------------

MANDATE_ATTRIBUTE_KEYS = ('delegations', 'mandates', 'authorizations', 'grants')

MANDATE_ACTIVE_STATES = frozenset({
    'active', 'effective', 'valid', 'granted', 'current', 'enabled', 'ok',
})

MANDATE_STATE_REASONS = {
    'revoked': 'MANDATE_REVOKED',
    'withdrawn': 'MANDATE_WITHDRAWN',
    'recalled': 'MANDATE_WITHDRAWN',
    'cancelled': 'MANDATE_REVOKED',
    'canceled': 'MANDATE_REVOKED',
    'terminated': 'MANDATE_REVOKED',
    'suspended': 'MANDATE_SUSPENDED',
    'paused': 'MANDATE_SUSPENDED',
    'stopped': 'MANDATE_SUSPENDED',
    'halted': 'MANDATE_SUSPENDED',
    'frozen': 'MANDATE_SUSPENDED',
    'closed': 'MANDATE_CLOSED',
    'expired': 'MANDATE_EXPIRED',
    'inactive': 'MANDATE_INACTIVE',
}

MANDATE_FLAG_REASONS = (
    (('revoked', 'withdrawn', 'cancelled', 'canceled', 'terminated'), 'MANDATE_REVOKED'),
    (('suspended', 'paused', 'stopped', 'blocked', 'frozen', 'halted'), 'MANDATE_SUSPENDED'),
    (('closed',), 'MANDATE_CLOSED'),
)

# 所有归属/委托类拒因都属于访问控制细节：默认在召回结果里静默拦阻，
# 只有具备审计/值守权限的调用方才在裁决回执中看到具体原因。
AUTHORIZATION_REASONS = frozenset({
    'AUDIENCE_DENIED',
    'UNVERIFIED_DISCLOSURE',
    'OWNERSHIP_DENIED',
    'MANDATE_NOT_LISTED',
    'MANDATE_PRINCIPAL_MISMATCH',
    'MANDATE_EXPIRED',
    'MANDATE_NOT_STARTED',
    'MANDATE_REGION_MISMATCH',
    'MANDATE_ROLE_MISSING',
    'MANDATE_REVOKED',
    'MANDATE_WITHDRAWN',
    'MANDATE_SUSPENDED',
    'MANDATE_CLOSED',
    'MANDATE_INACTIVE',
    'MANDATE_STATUS_INVALID',
})

# 诊断拒因的展示优先级：撤回/停办等生命周期事件先于时间、区域等条件。
MANDATE_REASON_PRIORITY = {
    'MANDATE_REVOKED': 0,
    'MANDATE_WITHDRAWN': 0,
    'MANDATE_SUSPENDED': 1,
    'MANDATE_CLOSED': 1,
    'MANDATE_INACTIVE': 1,
    'MANDATE_STATUS_INVALID': 2,
    'MANDATE_EXPIRED': 3,
    'MANDATE_NOT_STARTED': 3,
    'MANDATE_REGION_MISMATCH': 4,
    'MANDATE_ROLE_MISSING': 5,
    'MANDATE_PRINCIPAL_MISMATCH': 6,
    'MANDATE_NOT_LISTED': 7,
    'OWNERSHIP_DENIED': 8,
}

# 未在 policy.guard.reason_roles 中显式配置时，默认允许查看拒因的值守/审计角色。
# 普通受托专员角色（specialist/agent/trustee/...）不在其中，拒因对其保持静默。
DEFAULT_REASON_ROLES = (
    'desk', 'duty', 'operator', 'operations', 'clerk',
    'guard', 'auditor', 'audit', 'compliance', 'risk',
    'admin', 'administrator', 'supervisor', 'manager', 'reviewer',
)

REASON_ROLE_POLICY_KEYS = (
    'reason_roles', 'denial_roles', 'audit_roles',
    'viewer_roles', 'disclosure_roles', 'diagnostic_roles',
)

REASON_VISIBILITY_FLAGS = ('reveal_reasons', 'show_reasons', 'expose_denial_reasons')


@dataclass(frozen=True)
class Mandate:
    principal: str
    region: str
    span: Window
    roles: tuple = ()
    state: str = 'active'
    flags: tuple = ()


def parse_mandate(raw):
    order = mapping(raw, 'delegation')
    principal = identifier(order.get('principal'), 'delegate principal')
    if 'window' in order:
        span = Window.parse(order['window'])
    else:
        start = integer(order.get('valid_from', 0), 'mandate valid from')
        end = integer(order.get('valid_until', 2**53 - 1), 'mandate valid until')
        if start >= end:
            raise ContractError('INVERTED_WINDOW')
        span = Window(start, end)
    region = identifier(order.get('region', 'all'), 'mandate region')
    needed = strings(order.get('roles', order.get('required_roles', [])), 'mandate roles', 16)
    state = order.get('status', order.get('state', order.get('lifecycle', 'active')))
    if state is None:
        state = 'active'
    if not isinstance(state, str) or not state.strip():
        raise ContractError('BAD_MANDATE_STATUS')
    state = state.strip().casefold()
    flags = []
    for names, code in MANDATE_FLAG_REASONS:
        if any(order.get(name) is True for name in names):
            flags.append(code)
    active_flag = order.get('active', order.get('enabled'))
    if active_flag is False:
        flags.append('MANDATE_INACTIVE')
    return Mandate(principal, region, span, needed, state, tuple(flags))


def mandate_failure(mandate, request):
    """Return the authorization reason for a mandate held by ``request.actor``.

    ``None`` means the mandate is currently valid for this request.
    """
    if mandate.principal != request.actor:
        return 'MANDATE_PRINCIPAL_MISMATCH'
    if mandate.state in MANDATE_STATE_REASONS:
        return MANDATE_STATE_REASONS[mandate.state]
    if mandate.state not in MANDATE_ACTIVE_STATES:
        return 'MANDATE_STATUS_INVALID'
    if mandate.flags:
        return mandate.flags[0]
    if not mandate.span.includes(request.at):
        return 'MANDATE_EXPIRED' if request.at >= mandate.span.end else 'MANDATE_NOT_STARTED'
    if mandate.region != 'all' and mandate.region != request.region:
        return 'MANDATE_REGION_MISMATCH'
    if mandate.roles and not set(mandate.roles).intersection(request.roles):
        return 'MANDATE_ROLE_MISSING'
    return None


def mandate_records(source):
    """Return ``(raw_entries, attribute_key)`` for the first mandate list declared."""
    for key in MANDATE_ATTRIBUTE_KEYS:
        raw = source.get(key)
        if raw is not None:
            return sequence(raw, key, 30), key
    return None, None


def ownership_granted(source, request):
    """True/False when ``owners`` is declared, None when no ownership list exists."""
    restricted_to = source.get('owners')
    if restricted_to is None:
        return None
    return request.actor in strings(restricted_to, 'owners', 30)


def principal_decision(source, request):
    """Combine the two grant paths: document ownership or a valid mandate.

    The declared principal roster is fail-closed: when ``owners`` and/or
    ``delegations`` are present, an actor outside both grants is denied.
    Returns ``(granted, reason)``; ``reason`` is ``None`` when granted.
    """
    owners = ownership_granted(source, request)
    if owners is True:
        # 归属是独立的更强授权路径：业主本人不依赖委托记录（及其数据质量）放行。
        return True, None
    records, _ = mandate_records(source)
    if records is None:
        if owners is None:
            return True, None
        return False, 'OWNERSHIP_DENIED'

    mandates = [parse_mandate(raw) for raw in records]
    targeted = [mandate for mandate in mandates if mandate.principal == request.actor]
    if targeted:
        failures = [mandate_failure(mandate, request) for mandate in targeted]
        if any(failure is None for failure in failures):
            return True, None
        reason = min(failures, key=lambda code: MANDATE_REASON_PRIORITY.get(code, 9))
        return False, reason

    if owners is False:
        return False, 'OWNERSHIP_DENIED'
    return False, 'MANDATE_NOT_LISTED'


def reason_viewer(request, policy):
    """Whether the caller may see concrete denial reasons in the receipt.

    Role claims come from the trusted operational entry (same trust model as
    the rest of the guard). Policy may pin the viewer roles via
    ``guard.reason_roles`` (or an alias) or set a visibility flag; otherwise a
    conservative oversight/desk role set is used.
    """
    guard = policy.get('guard') if isinstance(policy, Mapping) else None
    guard = guard if isinstance(guard, Mapping) else {}
    for key in REASON_ROLE_POLICY_KEYS:
        if key in guard:
            wanted = set(strings(guard[key], key, 16))
            return bool(wanted.intersection(request.roles))
    if any(guard.get(key) is True for key in REASON_VISIBILITY_FLAGS):
        return True
    return bool(set(DEFAULT_REASON_ROLES).intersection(request.roles))


def authentication_required(attribute, request):
    # Backwards-compatible strict gate: a row declaring delegations only passes
    # when the actor matches a currently valid, in-region mandate. The unified
    # ownership-or-mandate decision lives in :func:`principal_decision`.
    escort = attribute.get('delegations')
    if escort is None:
        return False
    invitations = sequence(escort, 'delegations', 30)
    for raw in invitations:
        order = mapping(raw, 'delegation')
        principal = identifier(order.get('principal'), 'delegate principal')
        if principal != request.actor:
            continue
        gap = Window.parse(order.get('window', [0, 2**53-1]))
        channel = order.get('region', 'all')
        status = order.get('status', order.get('state', 'active'))
        revoked = order.get('revoked') is True or order.get('withdrawn') is True
        active_state = isinstance(status, str) and status.strip().casefold() in MANDATE_ACTIVE_STATES
        if (not revoked and active_state and gap.includes(request.at)
                and channel in ('all', request.region)):
            return False
    return True


def audience_decision(source, request, rules):
    label = source.get('audience')
    if label is None:
        return None
    code = identifier(label, 'audience')
    applicable = [grant for grant in rules.get(code, ()) if is_relevant(grant, request)]
    if not applicable:
        return 'AUDIENCE_DENIED'
    if any(grant.operation == 'exclude' for grant in applicable):
        return 'AUDIENCE_DENIED'
    return None


def evaluate(row, request, rules):
    source = row['attributes']
    # 受众排除优先级最高：即使持有窗内同区的有效委托，命中排除名单仍须拒绝。
    audience_reason = audience_decision(source, request, rules)
    if audience_reason is not None:
        return audience_reason
    # 归属与有效委托是并列的放行条文；任一成立即放行，否则静默给出拒因。
    granted, reason = principal_decision(source, request)
    return None if granted else reason


def reference_check(allowed, request, key, revision):
    row = allowed.get(key)
    return bool(row and row['revision'] == revision and Window(row['starts'], row['ends']).includes(request.at))


# 与早期 delegations 措辞保持兼容的别名。
Delegation = Mandate
parse_delegation = parse_mandate
delegation_failure = mandate_failure
