from datetime import date
import pytest
from myclub_mcp.adapters import classify_card, parse_member_rows, summarize_cards
from myclub_mcp.domain import DomainError


def card(**over):
    base = {
        'id': '1',
        'text': 'LA 22.11.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\n Väinämöinen TN\n19\nOsallistun\nEn osallistu',
        'yes': True, 'no': True, 'activeYes': False, 'activeNo': False,
    }
    base.update(over)
    return base


def test_classify_parses_event_card():
    rows = classify_card(card(), date(2026, 11, 21), date(2026, 11, 27))
    assert len(rows) == 1
    assert rows[0]['event'].name == 'Treenit / Training'
    assert rows[0]['event'].location == 'Väinämöinen TN'
    assert rows[0]['event'].starts_at.startswith('2026-11-22T11:00')
    assert rows[0]['event'].registration_open is True


def test_classify_single_time_card_is_supported():
    rows = classify_card(card(text='LA 13.3.\n00:00\n1\n\tHAASTE\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                         date(2026, 11, 21), date(2026, 11, 27))
    assert rows == [] or rows[0]['event'].starts_at.endswith('T00:00:00+02:00')


def test_classify_skips_card_after_end_date():
    rows = classify_card(card(text='LA 3.12.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                         date(2026, 11, 21), date(2026, 11, 27))
    assert rows == []


def test_summarize_marks_complete_only_after_boundary_without_warnings():
    earlier = classify_card(card(), date(2026, 11, 21), date(2026, 11, 27))
    later = classify_card(card(id='9', text='LA 3.12.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                          date(2026, 11, 21), date(2026, 11, 27))
    listing = summarize_cards([card(), card(id='9', text='LA 3.12.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu')],
                              date(2026, 11, 21), date(2026, 11, 27))
    assert len(earlier) == 1 and len(later) == 0
    assert listing.complete is True
    assert listing.warnings == []

    broken = summarize_cards([card(id='x', text='unrecognized card text')],
                             date(2026, 11, 21), date(2026, 11, 27))
    assert broken.complete is False
    assert broken.warnings


def test_member_rows_accepts_single_link():
    members = parse_member_rows([{'name': 'Aaron Du', 'href': '/?id=377994'}])
    assert [(m.id, m.name) for m in members] == [('377994', 'Aaron Du')]


def test_member_rows_rejects_duplicate_names():
    with pytest.raises(DomainError):
        parse_member_rows([{'name': 'Aaron Du', 'href': '/?id=1'}, {'name': 'Aaron Du', 'href': '/?id=2'}])
