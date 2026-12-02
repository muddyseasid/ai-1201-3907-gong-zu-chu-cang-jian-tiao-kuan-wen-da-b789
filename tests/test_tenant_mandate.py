from dataclasses import replace

from cellarnote.model import Request
from cellarnote.tenant_access.audience import Grant, evaluate, reason_viewer
from cellarnote.tenant_access.contracts import Window
from cellarnote.tenant_access.service import adjudicate, available
from tests.fixture import Base


AT = 15000
WINDOW = [10000, 20000]


def specialist(actor='agent-li', roles=('specialist',), at=AT, region='central'):
    return Request.parse({'query': '换锁', 'at': at, 'region': region,
                          'actor': actor, 'roles': list(roles), 'request_id': 'mandate-case'})


def mandate(**overrides):
    order = {'principal': 'agent-li', 'window': WINDOW, 'region': 'central'}
    order.update(overrides)
    return order


def clause_row(region='central', **attributes):
    return {
        'key': 'transfer-lock',
        'revision': 1,
        'title': '共租过户与代办换锁条款',
        'body': '共租过户、代办换锁需核验有效委托，窗内同区受托人可办理登记。',
        'group': 'tenancy',
        'region': region,
        'roles': [],
        'tags': ['换锁', '过户'],
        'facets': {'route': 'transfer'},
        'starts': 10000,
        'ends': 20000,
        'attributes': {'owners': ['lease-office'], **attributes},
    }


class TestMandateAdjudication(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.view = self.desk.catalog.read()

    def verdict(self, row, request=None, policy=None):
        data = replace(self.view, rows={'transfer-lock': row},
                       policy=policy or {'guard': {}})
        return adjudicate(data, request or specialist())

    def test_valid_in_window_same_region_trustee_is_not_killed(self):
        row = clause_row(delegations=[mandate()])
        verdict = self.verdict(row)
        self.assertIn('transfer-lock', verdict.eligible)
        self.assertEqual(verdict.blocks, {})
        # 旧契约的第二返回值只统计运行态原因，授权拒因保持静默。
        allowed, reasons = available(replace(self.view, rows={'transfer-lock': row},
                                            policy={'guard': {}}), specialist())
        self.assertIn('transfer-lock', allowed)
        self.assertEqual(reasons, {})

    def test_owner_passes_without_any_mandate(self):
        row = clause_row()
        owner = specialist(actor='lease-office', roles=())
        verdict = self.verdict(row, owner)
        self.assertIn('transfer-lock', verdict.eligible)

    def test_owner_passes_even_if_declared_mandate_is_for_others(self):
        row = clause_row(delegations=[mandate(principal='someone-else')])
        verdict = self.verdict(row, specialist(actor='lease-office', roles=()))
        self.assertIn('transfer-lock', verdict.eligible)

    def test_expired_mandate_is_silently_blocked(self):
        row = clause_row(delegations=[mandate(window=[10000, 15000])])
        # 区间左闭右开：at == end 即已过期（TRAP-23 同款边界）。
        verdict = self.verdict(row, specialist(at=15000))
        self.assertNotIn('transfer-lock', verdict.eligible)
        self.assertEqual(verdict.blocks['transfer-lock'], 'MANDATE_EXPIRED')
        allowed, reasons = available(replace(self.view, rows={'transfer-lock': row},
                                             policy={'guard': {}}), specialist(at=15000))
        self.assertNotIn('transfer-lock', allowed)
        self.assertEqual(reasons, {})

    def test_not_yet_started_mandate_is_blocked(self):
        row = clause_row(delegations=[mandate(window=[16000, 20000])])
        verdict = self.verdict(row, specialist(at=15000))
        self.assertEqual(verdict.blocks['transfer-lock'], 'MANDATE_NOT_STARTED')

    def test_cross_region_mandate_is_blocked(self):
        row = clause_row(delegations=[mandate(region='north')])
        verdict = self.verdict(row)
        self.assertNotIn('transfer-lock', verdict.eligible)
        self.assertEqual(verdict.blocks['transfer-lock'], 'MANDATE_REGION_MISMATCH')
        # mandate region='all' 的委托在任意区域有效（条文本身也面向 all 区域发布）。
        row_all = clause_row(region='all', delegations=[mandate(region='all')])
        self.assertIn('transfer-lock', self.verdict(row_all, specialist(region='north')).eligible)

    def test_withdrawn_and_revoked_mandate_loses_authority(self):
        for marker in ({'status': 'withdrawn'}, {'status': 'revoked'},
                       {'revoked': True}, {'withdrawn': True},
                       {'status': 'suspended'}, {'suspended': True}):
            row = clause_row(delegations=[mandate(**marker)])
            verdict = self.verdict(row)
            self.assertNotIn('transfer-lock', verdict.eligible, marker)
            self.assertTrue(verdict.blocks['transfer-lock'].startswith('MANDATE_'), marker)

    def test_unknown_lifecycle_status_fails_closed(self):
        row = clause_row(delegations=[mandate(status='pending-review')])
        verdict = self.verdict(row)
        self.assertEqual(verdict.blocks['transfer-lock'], 'MANDATE_STATUS_INVALID')

    def test_one_valid_mandate_rescues_an_expired_sibling(self):
        row = clause_row(delegations=[
            mandate(window=[10000, 12000]),
            mandate(window=WINDOW),
        ])
        self.assertIn('transfer-lock', self.verdict(row).eligible)

    def test_mandate_role_badge_is_required_when_declared(self):
        row = clause_row(delegations=[mandate(roles=['licensed-agent'])])
        missing = self.verdict(row, specialist(roles=('specialist',)))
        self.assertEqual(missing.blocks['transfer-lock'], 'MANDATE_ROLE_MISSING')
        granted = self.verdict(row, specialist(roles=('specialist', 'licensed-agent')))
        self.assertIn('transfer-lock', granted.eligible)

    def test_actor_not_listed_in_mandates_and_not_owner_is_denied(self):
        row = clause_row(delegations=[mandate(principal='agent-other')])
        verdict = self.verdict(row)
        self.assertEqual(verdict.blocks['transfer-lock'], 'OWNERSHIP_DENIED')

    def test_delegation_roster_without_owners_is_fail_closed(self):
        row = clause_row(owners=None, delegations=[mandate(principal='agent-other')])
        verdict = self.verdict(row)
        self.assertNotIn('transfer-lock', verdict.eligible)
        self.assertEqual(verdict.blocks['transfer-lock'], 'MANDATE_NOT_LISTED')

    def test_audience_exclusion_overrides_valid_mandate(self):
        policy = {'guard': {'audiences': [
            {'code': 'case-file', 'decision': 'include'},
            {'code': 'case-file', 'decision': 'exclude', 'roles': ['specialist']},
        ]}}
        row = clause_row(audience='case-file', delegations=[mandate()])
        verdict = self.verdict(row, specialist(), policy=policy)
        self.assertNotIn('transfer-lock', verdict.eligible)
        self.assertEqual(verdict.blocks['transfer-lock'], 'AUDIENCE_DENIED')
        # 没有命中排除角色的受托人仍可凭有效委托访问。
        other = specialist(roles=('clerk',))
        allowed = adjudicate(replace(self.view, rows={'transfer-lock': row}, policy=policy), other)
        self.assertIn('transfer-lock', allowed.eligible)

    def test_evaluate_keeps_audience_code_for_direct_callers(self):
        rules = {'case-file': [Grant('all', (), 'exclude', Window(0, 2**53 - 1))]}
        row = clause_row(audience='case-file', delegations=[mandate()])
        self.assertEqual(evaluate(row, specialist(), rules), 'AUDIENCE_DENIED')

    def test_fixture_default_actor_desk_matches_seeded_scaffold_shape(self):
        # 与 tests/test_tenant_access.py 的 QUERY（actor=desk, at=12000）同形。
        from tests.fixture import QUERY
        desk = Request.parse(QUERY)
        row = self.view.rows['first'] | {'attributes': {
            'owners': ['lease-office'],
            'delegations': [{'principal': 'desk', 'window': [11000, 14700], 'region': 'central'}],
        }}
        data = replace(self.view, rows={'first': row}, policy={'guard': {}})
        allowed, reasons = available(data, desk)
        self.assertIn('first', allowed)
        self.assertEqual(reasons, {})
        # 诊断入口可显式取回静默的委托拒因计数。
        expired = row | {'attributes': {'owners': ['lease-office'],
                                        'delegations': [{'principal': 'desk',
                                                         'window': [11000, 12000],
                                                         'region': 'central'}]}}
        data_expired = replace(self.view, rows={'first': expired}, policy={'guard': {}})
        allowed2, silent = available(data_expired, desk)
        self.assertNotIn('first', allowed2)
        self.assertEqual(silent, {})
        _, revealed = available(data_expired, desk, reveal_denials=True)
        self.assertEqual(revealed['MANDATE_EXPIRED'], 1)


class TestReasonVisibility(Base):
    def setUp(self):
        super().setUp()
        register = {
            'expected_epoch': 0,
            'operator': 'mandate-desk',
            'records': [clause_row(delegations=[mandate(window=[10000, 15000])])],
            'policy': {'guard': {}},
        }
        self.publication = self.desk.catalog.promote(register)
        self.assertEqual(self.publication['version'], 1)

    def find(self, **request_overrides):
        body = {'query': '代办换锁', 'at': 15000, 'region': 'central',
                'actor': 'agent-li', 'roles': ['specialist'], 'request_id': 'vis'}
        body.update(request_overrides)
        return self.desk.find(body)

    def test_plain_specialist_is_silently_blocked_without_reasons(self):
        answer = self.find(request_id='silent')
        self.assertEqual(answer['items'], [])
        self.assertNotIn('MANDATE_EXPIRED', answer['filtered'])
        self.assertNotIn('access_denials', answer)
        self.assertEqual(answer['filtered'], {})

    def test_oversight_role_sees_denial_reason(self):
        answer = self.find(roles=['specialist', 'guard'], request_id='guard-view')
        self.assertEqual(answer['items'], [])
        self.assertEqual(answer['filtered'].get('MANDATE_EXPIRED'), 1)
        self.assertEqual(answer['access_denials'],
                         [{'key': 'transfer-lock', 'reason': 'MANDATE_EXPIRED'}])

    def test_policy_reason_roles_grant_disclosure(self):
        # 重新发布一份带 reason_roles 策略的登记（新代际）。
        register = {
            'expected_epoch': self.publication['epoch'],
            'operator': 'mandate-desk',
            'records': [clause_row(delegations=[mandate(window=[10000, 15000])])],
            'policy': {'guard': {'reason_roles': ['audit']}},
        }
        self.desk.catalog.promote(register)
        answer = self.find(roles=['audit'], request_id='policy-view')
        self.assertEqual(answer['filtered'].get('MANDATE_EXPIRED'), 1)
        self.assertTrue(answer['access_denials'])

    def test_reason_viewer_helper_defaults(self):
        policy = {'guard': {}}
        self.assertTrue(reason_viewer(Request.parse({'at': AT, 'roles': ['auditor']}), policy))
        self.assertFalse(reason_viewer(Request.parse({'at': AT, 'roles': ['specialist']}), policy))
        configured = {'guard': {'reason_roles': ['audit']}}
        self.assertTrue(reason_viewer(Request.parse({'at': AT, 'roles': ['audit']}), configured))
        self.assertFalse(reason_viewer(Request.parse({'at': AT, 'roles': ['guard']}), configured))


class TestMandateCitation(Base):
    def test_valid_delegate_can_replay_original_quote(self):
        row = clause_row(delegations=[mandate()])
        register = {'expected_epoch': 0, 'operator': 'mandate-desk', 'records': [row],
                    'policy': {'guard': {}}}
        self.desk.catalog.promote(register)
        segment = {'query': '换锁', 'at': AT, 'region': 'central', 'actor': 'agent-li',
                   'roles': ['specialist'], 'version': 1, 'document': 'transfer-lock',
                   'revision': 1, 'start': 0, 'end': len(row['body'])}
        checked = self.desk.citation(segment)
        self.assertEqual(checked['quote'], row['body'])
        self.assertEqual(checked['document'], 'transfer-lock')

    def test_expired_delegate_cannot_cite(self):
        row = clause_row(delegations=[mandate(window=[10000, 15000])])
        register = {'expected_epoch': 0, 'operator': 'mandate-desk', 'records': [row],
                    'policy': {'guard': {}}}
        self.desk.catalog.promote(register)
        from cellarnote.model import Missing
        segment = {'query': '换锁', 'at': 15000, 'region': 'central', 'actor': 'agent-li',
                   'roles': ['specialist'], 'version': 1, 'document': 'transfer-lock',
                   'revision': 1, 'start': 0, 'end': 10}
        with self.assertRaises(Missing):
            self.desk.citation(segment)
