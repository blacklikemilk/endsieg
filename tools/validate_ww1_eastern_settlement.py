"""Check eastern-conference flag values and script flow without launching HOI4.

The small interpreter exercises this chain's conditions/effects only. It is not
an engine emulator and does not replace checking the UI in a loaded campaign.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import argparse

from validate_1194_compatibility import parse, scalar, walk


@dataclass
class Flag:
    value: int
    since: int
    duration: int | None = None


class Conference:
    def __init__(self, effects, triggers, enemies=('RIE',)):
        self.effects, self.triggers = effects, triggers
        self.enemies = set(enemies)
        self.flags = {tag: {} for tag in ('GER', 'RIE', 'SOV', 'AUH')}
        self.targets = {}
        self.events = []
        self.day = 0

    def flag(self, tag, name):
        f = self.flags[tag].get(name)
        return f if f and (f.duration is None or self.day < f.since + f.duration) else None

    def scope(self, key):
        if key.startswith('event_target:'):
            return self.targets[key.split(':', 1)[1]]
        return key

    def test(self, nodes, tag):
        return all(self.condition(n, tag) for n in nodes)

    def condition(self, n, tag):
        key, value = n.key, scalar(n.value)
        if key == 'NOT':
            return not any(self.condition(ch, tag) for ch in n.children)
        if key == 'OR':
            return any(self.condition(ch, tag) for ch in n.children)
        if key == 'AND':
            return self.test(n.children, tag)
        if key == 'any_country':
            return any(self.test(n.children, country) for country in self.flags)
        if key in self.flags or key.startswith('event_target:'):
            return self.test(n.children, self.scope(key))
        if key in self.triggers:
            return self.test(self.triggers[key].children, tag) == (value == 'yes')
        if key == 'custom_trigger_tooltip':
            return self.test([ch for ch in n.children if ch.key != 'tooltip'], tag)
        if key == 'has_country_flag':
            if n.children:
                fields = {ch.key: ch for ch in n.children}
                flag = self.flag(tag, scalar(fields['flag'].value))
                if flag is None:
                    return False
                if 'days' in fields:
                    days = fields['days']
                    assert days.op == '>', days
                    return self.day - flag.since > int(days.value)
                raise AssertionError('Unsupported flag comparison')
            flag = self.flag(tag, value)
            return flag is not None and flag.value > 0
        if key == 'tag':
            return tag == value
        if key == 'exists':
            return (tag in self.enemies or tag in {'GER', 'AUH'}) == (value == 'yes')
        if key in {'is_subject', 'is_in_faction_with', 'has_capitulated'}:
            return value == 'no' if key != 'is_in_faction_with' else False
        if key == 'has_war_with':
            return tag in self.enemies and value == 'GER'
        if key == 'has_completed_focus':
            return tag == 'GER' and value == 'GE1_D_eastern_peace_framework'
        if key in {'has_start_date', 'date'}:
            assert n.op == '<'
            return (1916, 1, 1) < tuple(map(int, value.split('.')))
        if key == 'has_global_flag':
            return False
        if key == 'has_event_target':
            return value in self.targets
        raise AssertionError(f'Unsupported trigger: {key}')

    def run(self, nodes, tag):
        previous_if = None
        for n in nodes:
            key, value = n.key, scalar(n.value)
            if key in {'if', 'else_if', 'else'}:
                limit = next((ch for ch in n.children if ch.key == 'limit'), None)
                eligible = key == 'if' or previous_if is False
                passed = eligible and (limit is None or self.test(limit.children, tag))
                if passed:
                    self.run([ch for ch in n.children if ch.key != 'limit'], tag)
                previous_if = passed if key == 'if' else previous_if or passed
            elif key in self.flags or key.startswith('event_target:'):
                self.run(n.children, self.scope(key))
            elif key in {'hidden_effect', 'immediate'}:
                self.run(n.children, tag)
            elif key in self.effects:
                assert value == 'yes'
                self.run(self.effects[key].children, tag)
            elif key == 'set_country_flag':
                if n.children:
                    fields = {ch.key: scalar(ch.value) for ch in n.children}
                    self.flags[tag][fields['flag']] = Flag(int(fields.get('value', '0')), self.day, int(fields['days']))
                else:
                    self.flags[tag][value] = Flag(1, self.day)
            elif key == 'clr_country_flag':
                self.flags[tag].pop(value, None)
            elif key == 'save_event_target_as':
                self.targets[value] = tag
            elif key in {'country_event', 'news_event'}:
                fields = {ch.key: scalar(ch.value) for ch in n.children}
                self.events.append((key, tag, fields['id'], int(fields.get('days', '0'))))
            elif key == 'custom_effect_tooltip':
                pass
            else:
                raise AssertionError(f'Unsupported effect: {key}')


def check(repo):
    effects_path = 'common/scripted_effects/WWI_GER_eastern_settlement.txt'
    trigger_path = 'common/scripted_triggers/WWI_GER_eastern_settlement.txt'
    event_path = 'events/WWI_GER_eastern_settlement.txt'
    paths = [effects_path, trigger_path, event_path, 'events/WWI - Russian Empire.txt', 'common/decisions/WWI_GER_eastern_settlement.txt']
    scripts = {rel: parse((repo / rel).read_text(encoding='utf-8-sig')) for rel in paths}
    effects = {n.key: n for n in scripts[effects_path]}
    triggers = {n.key: n for n in scripts[trigger_path]}
    timed = 0
    for rel, nodes in scripts.items():
        for n, _ in walk(nodes):
            if n.key != 'set_country_flag' or not n.children:
                continue
            fields = {ch.key: scalar(ch.value) for ch in n.children}
            if fields.get('flag', '').startswith(('WW1_eastern_', 'RUS_ww1_brest_')) and 'days' in fields:
                assert fields.get('value') == '1', (rel, fields)
                timed += 1
    assert timed == 22, timed
    for rel in [effects_path, trigger_path, event_path, paths[-1]]:
        for n, _ in walk(scripts[rel]):
            if n.key.startswith('WW1_eastern_') and n.value in ('yes', 'no'):
                assert n.key in effects or n.key in triggers, (rel, n.key)

    events = {scalar(ch.value): n for n in scripts[event_path] if n.key in {'country_event', 'news_event'} for ch in n.children if ch.key == 'id'}
    assert len(events) == 16
    for event_id, definition in events.items():
        options = [ch for ch in definition.children if ch.key == 'option']
        if event_id.endswith('.4'):
            # Sending and accepting the status quo can never appear together.
            names = {scalar(node.value) for opt in options for node in opt.children if node.key == 'name'}
            assert {'WW1_eastern_accept_status_quo', 'WW1_eastern_propose_status_quo'} <= names
            assert len(options) <= 5
        else:
            assert len(options) <= 4, event_id
    decision = scripts[paths[-1]][0].children[0]
    complete = next(n for n in decision.children if n.key == 'complete_effect')
    available = next(n for n in decision.children if n.key == 'available')
    assert any(n.key == 'days_re_enable' and scalar(n.value) == '60' for n in decision.children)
    deadline = next(n for n in events['ww1_eastern_settlement.7'].children if n.key == 'trigger')
    checks = 0
    for enemies, selected in [(('RIE',), 'RIE'), (('SOV',), 'SOV'), (('RIE', 'SOV'), 'SOV')]:
        game = Conference(effects, triggers, enemies)
        # Reopen from a save with markers recorded but not set to true.
        game.flags['GER']['WW1_eastern_conference_live'] = Flag(0, -20, 62)
        game.flags['GER']['WW1_eastern_offer_pending'] = Flag(0, -20, 65)
        game.flags[selected]['WW1_eastern_drafting'] = Flag(0, -20, 65)
        assert game.test(available.children, 'GER')
        game.run(complete.children, 'GER')
        assert game.targets['WW1_eastern_delegate'] == selected
        assert game.flag('GER', 'WW1_eastern_conference_live').value == 1
        assert game.flag('GER', 'WW1_eastern_offer_pending').value == 1
        assert game.flag(selected, 'WW1_eastern_drafting').value == 1
        assert not game.test(available.children, 'GER')
        assert sorted((e[2], e[3]) for e in game.events) == [
            ('ww1_eastern_settlement.11', 0), ('ww1_eastern_settlement.12', 4),
            ('ww1_eastern_settlement.4', 9), ('ww1_eastern_settlement.7', 60),
        ]
        queued = list(game.events)
        game.day = 2
        game.run(complete.children, 'GER')
        assert game.events == queued, 'Repeat click queued a second conference'
        assert game.flag('GER', 'WW1_eastern_conference_live').since == 0
        game.day = 59
        assert not game.test(deadline.children, 'GER'), 'Old timer ended new talks'
        game.day = 60
        assert game.test(deadline.children, 'GER'), 'Current timer cannot end talks'
        game.day = 9
        reply = next(n for n in events['ww1_eastern_settlement.4'].children if n.key == 'trigger')
        assert game.test(reply.children, 'GER'), 'First drafting event cannot open'
        game.run(effects['WW1_eastern_receive_armistice'].children, selected)
        assert game.test(triggers['WW1_eastern_russian_reply_due'].children, selected)
        assert not game.test(triggers['WW1_eastern_german_reply_due'].children, selected)
        game.run(effects['WW1_eastern_send_status_quo_counter'].children, selected)
        assert game.test(triggers['WW1_eastern_german_reply_due'].children, selected)
        game.run(effects['WW1_eastern_refuse_lesser_terms'].children, selected)
        assert not game.test(available.children, 'GER')
        game.day = 68
        assert not game.test(available.children, 'GER')
        game.day = 69
        assert game.test(available.children, 'GER'), 'Breakdown cooldown did not expire'
        checks += 1

    game = Conference(effects, triggers, ())
    game.run(complete.children, 'GER')
    assert not game.events and not game.targets
    game = Conference(effects, triggers)
    game.flags['GER']['WW1_eastern_talks_suspended'] = Flag(1, 0, 60)
    game.run(complete.children, 'GER')
    assert not game.events and not game.targets
    print(f'PASS: {len(scripts)} scripts parse; {timed} timed flags have value=1; bounded scripted references resolve.')
    print(f'PASS: {checks} delegate scenarios; first-event eligibility; reply phases; repeat-click guard; 60-day cooldown; invalid/cooling-down openings.')
    print('Non-launch checks only: verify popups and button availability in HOI4 after restart.')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    check(ap.parse_args().repo)
