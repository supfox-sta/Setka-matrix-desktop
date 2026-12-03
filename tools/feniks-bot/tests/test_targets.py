from feniks.targets import extract_target_mxid, normalize_mxid

DOMAIN = "matrix.setka-matrix.ru"


def test_localpart_only():
    target, reason = extract_target_mxid("@evxrst спам", default_domain=DOMAIN)
    assert target == "@evxrst:matrix.setka-matrix.ru"
    assert reason == "спам"


def test_wrong_domain_fixed():
    target, _ = extract_target_mxid("@kozlik:setka-matrix.ru тест", default_domain=DOMAIN)
    assert target == "@kozlik:matrix.setka-matrix.ru"


def test_matrix_to_link():
    text = "/warn [evxrst](https://matrix.to/#/@evxrst:matrix.setka-matrix.ru) спам"
    target, reason = extract_target_mxid(text, default_domain=DOMAIN)
    assert target == "@evxrst:matrix.setka-matrix.ru"
    assert "спам" in reason


def test_normalize_mxid():
    assert normalize_mxid("evxrst", DOMAIN) == "@evxrst:matrix.setka-matrix.ru"
