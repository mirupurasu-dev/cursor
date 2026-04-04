from pathlib import Path

from x_autoposter.store import Store


def test_store_init_and_job(tmp_path: Path) -> None:
    s = Store(tmp_path)
    s.init_db()
    j = s.add_post_job("default", "hello", approved=True)
    assert j.state == "pending"
    got = s.get_post_job(j.id)
    assert got is not None
    assert got.body == "hello"
