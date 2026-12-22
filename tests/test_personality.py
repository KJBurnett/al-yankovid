def test_personality_functions_nonempty():
    import personality
    funcs = ['get_ack', 'get_heavy_compression_quip', 'get_error', 'get_top_user_quip', 'get_greeting']
    for fn in funcs:
        assert hasattr(personality, fn)
        val = getattr(personality, fn)()
        assert isinstance(val, str) and val.strip() != ''


def test_compression_rotates_between_all_lines(monkeypatch):
    import personality

    pool = personality.AL_HEAVY_COMPRESSION_QUIPS
    assert len(set(pool)) == len(pool)
    for i, line in enumerate(pool):
        monkeypatch.setattr(personality.random, 'choice', lambda choices: choices[i])
        assert personality.get_heavy_compression_quip() == line


def test_new_batch_ack_renders_count(monkeypatch):
    import personality

    quip = '{count} links?! Good thing I wore my bulk-download slacks.'
    assert quip in personality.AL_BATCH_ACK_QUIPS
    monkeypatch.setattr(personality.random, 'choice', lambda choices: quip)
    assert personality.get_batch_ack(3) == '3 links?! Good thing I wore my bulk-download slacks.'


def test_every_quip_formats_and_names_the_service(monkeypatch):
    import personality

    quips = []
    for quip in personality.AL_QUIPS:
        monkeypatch.setattr(personality.random, 'choice', lambda _, quip=quip: quip)
        quips.append(personality.get_quip('Discord'))
    assert "Streaming questionably to a Discord chat near you!" in quips
    assert not any('{' in quip for quip in quips)
