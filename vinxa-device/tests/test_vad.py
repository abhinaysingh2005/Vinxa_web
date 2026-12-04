from device.core.vad import SpeechGate
from device.core.protocol import FRAME_BYTES

SILENCE = bytes(FRAME_BYTES)
SPEECH = b'\x01' * FRAME_BYTES

def test_gate_pre_roll_and_silence():
    gate = SpeechGate(classifier=lambda f: f == SPEECH, pre_roll_ms=400, silence_ms=100)
    for _ in range(25):
        assert gate.feed(SILENCE) == []
    assert gate.feed(SPEECH) == []
    assert gate.feed(SPEECH) == []
    events = gate.feed(SPEECH)
    assert events[0].type == 'speech.started'
    assert events[0].start_ms == 160
    assert len(events[1:]) == 20
    for _ in range(4):
        assert [e.type for e in gate.feed(SILENCE)] == ['audio']
    assert [e.type for e in gate.feed(SILENCE)] == ['audio', 'speech.ended']
    assert gate.feed(SILENCE) == []
    assert gate.finish() == []

def test_finish_while_speaking():
    gate = SpeechGate(classifier=lambda _: True)
    for _ in range(3): gate.feed(SPEECH)
    assert [e.type for e in gate.finish()] == ['speech.ended']

def test_bad_frame():
    import pytest
    with pytest.raises(ValueError): SpeechGate(classifier=lambda _: False).feed(b'123')

def test_real_vad_silence():
    gate = SpeechGate()
    assert all(gate.feed(SILENCE) == [] for _ in range(100))
