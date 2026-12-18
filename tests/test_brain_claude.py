from puspa.brain import Database, EngineConfig, contains_secret, redact, tokenize
from puspa.brain.types import Memory
from puspa.pwa.brain_route import classify_input

def test_secrets_redacted():
    assert contains_secret("gsk_12345678901234567890abcd")
    assert "gsk_" not in redact("key gsk_12345678901234567890abcd")

def test_db_migrates():
    db = Database(":memory:")
    assert db.migrate() >= 1 and db.schema_version() >= 1

def test_config_budgets_in_route():
    r = classify_input("halo")
    assert r.to_dict()["budget"]["max_steps"] == EngineConfig().budgets["trivial"][0]
    assert classify_input("analisis mendalam semua sisi").to_dict()["budget"]["max_revisions"] == 2

def test_tokenize_id():
    assert "biru" in tokenize("ingat warna favorit saya biru")
