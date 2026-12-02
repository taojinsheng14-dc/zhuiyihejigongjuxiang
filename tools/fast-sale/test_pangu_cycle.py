import unittest
from dataclasses import replace
from pangu_cycle import Cycle, Entrance, Observation, Phase


class PanguCycleTests(unittest.TestCase):
    def setUp(self):
        self.c = Cycle('local-binding', [Entrance('英雄之路', 'map-a', '进入英雄之路', 0),
                                          Entrance('远古战场', 'map-b', '进入远古战场', 0)],
                       empty_seconds=10)
        self.o = Observation(0, 'local-binding', 'playing', 'town', True)

    def step(self, t, **kw):
        if 'menu_cost' in kw and 'menu_currency' not in kw:
            kw['menu_currency'] = '元宝'
        self.o = replace(self.o, sampled_at=t, **kw)
        return self.c.step(self.o, t)

    def hunt(self):
        self.assertEqual(self.step(0).kind, 'open_npc')
        self.assertEqual(self.step(1, panel='npc', npc='英雄之路',
                                   menu_label='进入英雄之路', menu_cost=0).kind, 'enter')
        self.assertEqual(self.step(2, panel='', in_town=False, map_id='map-a',
                                   hunt_enabled=False).kind, 'enable_native_hunt')
        self.step(3, hunt_enabled=True, experience=100, monster_count=0)

    def test_confirmed_cycle_rotates_only_after_town(self):
        self.hunt()
        self.step(4, return_stone_verified=True)
        for t in range(5, 14):
            self.step(t)
        self.assertEqual(self.step(14).kind, 'return_slot_2')
        self.assertEqual(self.step(15).kind, 'wait')
        self.assertEqual(self.c.index, 0)
        self.assertEqual(self.step(16, map_id='temporary-field').kind, 'wait')
        self.assertEqual(self.c.index, 0)
        self.step(17, in_town=True, map_id='town')
        a = self.step(18)
        self.assertEqual((a.kind, a.target), ('open_npc', '远古战场'))

    def test_no_duplicate_clicks_while_waiting(self):
        self.assertEqual(self.step(0).kind, 'open_npc')
        self.assertEqual(self.step(1).kind, 'wait')
        self.assertEqual(self.step(21).kind, 'stop')

    def test_unknown_price_never_enters(self):
        self.c.entrances[0] = Entrance('英雄之路', 'map-a', '进入英雄之路')
        self.step(0)
        self.assertEqual(self.step(1, panel='npc', npc='英雄之路',
                                   menu_label='进入英雄之路', menu_cost=0).kind, 'stop')

    def test_mismatch_menu_or_fee_stops(self):
        for changes in ({'npc': '其他NPC'}, {'menu_cost': 1}, {'menu_label': '购买'}):
            with self.subTest(changes=changes):
                self.setUp()
                self.step(0)
                params = dict(panel='npc', npc='英雄之路', menu_label='进入英雄之路', menu_cost=0)
                params.update(changes)
                self.assertEqual(self.step(1, **params).kind, 'stop')

    def test_monsters_or_missing_xp_reset_empty_interval(self):
        self.hunt()
        self.step(4, return_stone_verified=True)
        self.step(13, monster_count=1)
        self.step(14, monster_count=0)
        self.assertEqual(self.step(23).kind, 'wait')
        self.step(24, experience=None)
        self.step(25, experience=100)
        self.assertEqual(self.step(34).kind, 'wait')

    def test_progress_resets_empty_interval(self):
        self.hunt()
        self.step(4, return_stone_verified=True)
        self.step(13, experience=101)
        self.step(14)
        self.assertEqual(self.step(23).kind, 'wait')

    def test_inventory_pauses_without_closing_or_clicking(self):
        self.hunt()
        self.assertEqual(self.step(4, panel='inventory').kind, 'wait')
        self.assertEqual(self.step(100, panel='').kind, 'wait')
        self.assertEqual(self.c.phase, Phase.HUNTING)

    def test_unsafe_state_never_inputs(self):
        for changes in ({'binding': 'other'}, {'status': 'disconnected'},
                        {'status': 'dead'}, {'panel': 'unknown'}, {'items_clear': False}):
            with self.subTest(changes=changes):
                self.setUp()
                self.assertEqual(self.step(0, **changes).kind, 'stop')

    def test_stale_or_repeated_sample_stops(self):
        self.assertEqual(self.c.step(self.o, 4).kind, 'stop')
        self.setUp()
        self.step(0)
        self.assertEqual(self.c.step(self.o, 1).kind, 'stop')

    def test_wrong_map_or_missing_stone_never_returns(self):
        self.hunt()
        self.step(4)
        for t in range(5, 14):
            self.step(t)
        self.assertEqual(self.step(14).kind, 'stop')
        self.setUp()
        self.hunt()
        self.assertEqual(self.step(4, map_id='other').kind, 'stop')

    def test_sampling_gap_does_not_prove_continuous_emptiness(self):
        self.hunt()
        self.step(4, return_stone_verified=True)
        self.assertEqual(self.step(100).kind, 'wait')
        self.assertEqual(self.c.empty_since, 100)

    def test_paid_entry_requires_remaining_explicit_authorization(self):
        self.c.entrances[0] = Entrance('英雄之路', 'map-a', '进入英雄之路', 400,
                                        entry_limit=1)
        self.step(0)
        a = self.step(1, panel='npc', npc='英雄之路', menu_label='进入英雄之路', menu_cost=400)
        self.assertEqual(a.kind, 'enter')
        self.assertEqual(self.c.entry_attempts[0], 1)
        self.c.phase = Phase.MENU
        self.assertEqual(self.step(2).kind, 'stop')

    def test_currency_mismatch_rejected_even_when_amount_matches(self):
        self.step(0)
        self.assertEqual(self.step(1, panel='npc', npc='英雄之路',
                                   menu_label='进入英雄之路', menu_cost=0,
                                   menu_currency='金币').kind, 'stop')


if __name__ == '__main__':
    unittest.main()
