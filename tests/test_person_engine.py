from collections import namedtuple

from sentryzero.engine import CheckPerson, EndClip, SendAlert, StartClip
from sentryzero.person_engine import PersonEngine, StatusUpdate, StayEnded

B = namedtuple("B", "x1 y1 x2 y2")
P = [B(100, 100, 200, 300)]
P2 = [B(100, 100, 200, 300), B(300, 100, 400, 300)]
P3 = P2 + [B(500, 100, 600, 300)]


def stay(e, until, start=1, boxes=P):
    """Frame then person for each whole second; returns every action produced."""
    out = []
    for t in range(start, until + 1):
        out += e.on_frame(t, False)
        out += e.on_person(t, boxes)
    return out


def eng(**kw):
    return PersonEngine(max_clip_s=60, check_interval_s=1, cooldown_s=60, **kw)


def test_motion_only_checks_and_records_nothing():
    e = eng()
    assert e.on_frame(0.0, True) == [CheckPerson()]
    assert e.on_person(0.4, []) == [] and not e.recording


def test_a_person_starts_a_stay_with_an_alert():
    e = eng(); e.on_frame(0.0, True)
    assert e.on_person(0.4, P) == [StartClip(), SendAlert()] and e.recording


def test_checks_every_second_during_a_stay_without_motion():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    assert CheckPerson() in e.on_frame(1.5, False)


def test_a_walk_by_ends_30_s_after_the_last_person():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    assert e.on_frame(30.3, False) == [CheckPerson()]
    assert e.on_frame(30.5, False) == [EndClip(True), StayEnded()]


def test_missed_checks_never_end_or_split_a_stay():         # Review Focus 4
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    for t in range(1, 21):
        e.on_frame(t, False); e.on_person(t + 0.4, [])
    assert e.on_person(20.9, P) == [] and e.recording


def test_pieces_split_at_60_s_and_the_status_starts():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    assert e.on_frame(60.4, False)[:3] == [EndClip(True), StartClip(), StatusUpdate(1)]


def test_later_pieces_are_sent_only_if_the_person_moved():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=120, start=61)
    assert e.on_frame(120.4, False)[0] == EndClip(False)
    stay(e, until=149, start=121)
    lower = [B(100, 200, 200, 400)]
    stay(e, until=180, start=150, boxes=lower)
    assert e.on_frame(180.4, False)[0] == EndClip(True)


def test_status_every_minute_while_the_stay_goes_on():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=120, start=61)
    assert StatusUpdate(2) in e.on_frame(120.4, False)
    stay(e, until=180, start=121)
    assert StatusUpdate(3) in e.on_frame(180.4, False)


def test_one_alert_per_stay_and_a_new_one_for_more_people():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    acts = stay(e, until=60)
    acts += e.on_frame(60.4, False)
    acts += stay(e, until=69, start=61)
    assert SendAlert() not in acts
    e.on_frame(70, False)
    assert e.on_person(70, P2) == [SendAlert()]
    stay(e, until=120, start=71, boxes=P2)
    assert e.on_frame(120.4, False)[0] == EndClip(True)


def test_more_people_inside_the_cooldown_still_counts_as_moved():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=69, start=61)
    e.on_frame(70, False)
    assert e.on_person(70, P2) == [SendAlert()]
    stay(e, until=120, start=71, boxes=P2)
    assert e.on_frame(120.4, False)[0] == EndClip(True)
    stay(e, until=124, start=121, boxes=P2)
    e.on_frame(125, False)
    assert e.on_person(125, P3) == []
    stay(e, until=180, start=126, boxes=P3)
    assert e.on_frame(180.4, False)[0] == EndClip(True)


def test_empty_results_change_nothing():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    for t in range(61, 121):
        e.on_frame(t, False)
        e.on_person(t, P if t % 2 else [])
    assert e.on_frame(120.4, False)[0] == EndClip(False)


def test_disarmed_records_only_with_record_when_disarmed_and_never_alerts():
    assert eng(armed=False).on_frame(0.0, True) == []
    e = eng(armed=False, record_when_disarmed=True)
    assert e.on_frame(0.0, True) == [CheckPerson()] and e.on_person(0.4, P) == [StartClip()]
    stay(e, until=60)
    assert StatusUpdate(1) not in e.on_frame(60.4, False)


def test_disarm_or_finish_ends_the_stay():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    assert e.set_armed(False, 5.0) == [EndClip(True), StayEnded()]
    e2 = eng(); e2.on_frame(0.0, True); e2.on_person(0.4, P)
    assert e2.finish() == [EndClip(True), StayEnded()] and e2.finish() == []


def test_a_refound_person_is_not_movement():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P2)
    stay(e, until=60, boxes=P2)
    e.on_frame(60.4, False)
    for t in range(61, 121):
        e.on_frame(t, False)
        e.on_person(t, P2[:1] if t % 4 == 0 else P2)
    assert e.on_frame(120.4, False)[0] == EndClip(False)


def test_arming_mid_stay_alerts_once_and_sends_that_piece():
    e = eng(armed=False, record_when_disarmed=True)
    e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=69, start=61)
    assert e.set_armed(True, 70) == []
    e.on_frame(70, False)
    assert e.on_person(70, P) == [SendAlert()]
    assert e.on_person(71, P) == []
    stay(e, until=120, start=72)
    assert e.on_frame(120.4, False)[0] == EndClip(True)


def test_a_stay_inside_the_cooldown_alerts_at_the_first_detection_after_it():
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    e.finish()
    assert e.on_person(20.4, P) == [StartClip()]
    assert SendAlert() not in stay(e, until=60, start=21)
    assert e.on_person(61, P) == [SendAlert()]
    assert e.on_person(62, P) == []


def test_note_alert_sends_the_piece_in_progress():
    # The service notes the fresh alert it sent after /unmute: that piece's video goes out.
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=90, start=61)
    assert e.note_alert(90) is None
    stay(e, until=120, start=91)
    assert e.on_frame(120.4, False)[0] == EndClip(True)


def test_an_alert_the_service_sent_counts_for_the_cooldown():
    # The fresh alert after /unmute is the stay's alert, and the last one: more people seconds later don't
    # alert again, and neither does a new stay within the minute.
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    stay(e, until=60)
    e.on_frame(60.4, False)
    stay(e, until=89, start=61)
    e.note_alert(90)
    e.on_frame(95, False)
    assert e.on_person(95, P2) == []
    assert e.finish() == [EndClip(True), StayEnded()]
    assert e.on_person(120, P) == [StartClip()]  # 30 s after the service's alert
    assert e.on_person(150, P) == [SendAlert()]  # the minute is over


def test_an_alert_the_service_sent_is_the_stays_one_alert():
    # A stay that began inside the cooldown has had no alert yet; the service's fresh alert is its alert.
    e = eng(); e.on_frame(0.0, True); e.on_person(0.4, P)
    e.finish()
    assert e.on_person(20.4, P) == [StartClip()]
    e.note_alert(30)
    assert SendAlert() not in stay(e, until=100, start=21)


def test_note_alert_without_a_stay_does_nothing():
    e = eng()
    e.note_alert(0.0)
    assert not e.recording and e.on_frame(0.0, False) == []
    e.on_frame(1.0, True); e.on_person(1.4, P)  # the next stay's later pieces still need movement
    stay(e, until=61, start=2)
    e.on_frame(61.4, False)
    stay(e, until=121, start=62)
    assert e.on_frame(121.4, False)[0] == EndClip(False)
