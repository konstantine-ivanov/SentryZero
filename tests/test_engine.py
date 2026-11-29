from sentryzero.engine import CheckPerson, EndClip, EventEngine, SendAlert, StartClip


def eng(**kw):
    return EventEngine(post_roll_s=10, max_clip_s=60, check_interval_s=1, cooldown_s=60, **kw)


def test_motion_starts_clip_and_checks():
    assert eng().on_frame(0.0, True) == [StartClip(), CheckPerson()]


def test_post_roll_ends_clip():
    e = eng()
    e.on_frame(0.0, True)
    assert e.on_frame(9.9, False) == [] and e.on_frame(10.0, False) == [EndClip(False)]


def test_motion_extends_clip():
    e = eng()
    e.on_frame(0.0, True)
    e.on_frame(8.0, True)
    assert e.on_frame(17.9, False) == [] and e.on_frame(18.0, False) == [EndClip(False)]


def test_max_clip_splits():
    e = eng()
    acts = [a for t in range(61) for a in e.on_frame(float(t), True)]
    assert acts[-3:] == [EndClip(False), StartClip(), CheckPerson()]


def test_check_interval_and_busy():
    e = eng()
    e.on_frame(0.0, True)
    assert CheckPerson() not in e.on_frame(0.5, True)
    assert CheckPerson() in e.on_frame(1.0, True)
    assert CheckPerson() not in e.on_frame(2.0, True, detector_busy=True)
    assert CheckPerson() not in e.on_frame(3.0, False)


def test_alert_cooldown():
    e = eng()
    e.on_frame(0.0, True)
    assert e.on_person(0.2, True) == [SendAlert()]
    assert e.on_person(30.0, True) == [] and e.on_person(60.2, True) == [SendAlert()]


def test_person_marks_clip_as_seen():
    e = eng()
    e.on_frame(0.0, True)
    e.on_person(0.2, True)
    assert e.on_frame(10.0, False) == [EndClip(True)]


def test_split_clip_starts_unseen():
    e = eng()
    e.on_frame(0.0, True)
    e.on_person(0.2, True)
    assert e.on_frame(60.0, True)[:2] == [EndClip(True), StartClip()]
    assert e.on_frame(70.0, False) == [EndClip(False)]


def test_disarmed_does_nothing():
    assert eng(armed=False).on_frame(0.0, True) == []


def test_disarm_mid_clip_ends_it():
    e = eng()
    e.on_frame(0.0, True)
    assert e.set_armed(False, 3.0) == [EndClip(False)] and not e.recording


def test_record_when_disarmed_records_without_checks_or_alerts():
    e = eng(armed=False, record_when_disarmed=True)
    assert e.on_frame(0.0, True) == [StartClip()] and e.on_person(0.5, True) == []


def test_finish_ends_clip_in_progress():
    e = eng()
    e.on_frame(0.0, True)
    e.on_person(0.2, True)
    assert e.finish() == [EndClip(True)] and not e.recording
    assert e.finish() == []
