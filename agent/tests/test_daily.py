import io
import json
import subprocess
import sys
from datetime import timedelta

import httpx
import pytest

from fakes import FakeLLM
from radar import cli
from radar.budget import BudgetExceeded
from radar.daily import run_daily
from radar.models import Draft, FactCard, Score, StoryText
from radar.score import ScoreBatch
from radar.store import SqliteStore
from test_cli import ARTICLE_HTML, rss, write_sources

ADMIN = "https://admin.example.com"
SECRETS = {
    "RADAR_INGEST_TOKEN": "test-ingest-token",
    "TELEGRAM_BOT_TOKEN": "123456:test-bot-token",
    "ANTHROPIC_API_KEY": "test-anthropic-key",
    "RADAR_SMTP_PASSWORD": "test-smtp-password",
    "RADAR_STATE_KEY": "test-passphrase-0123456789",
}
ENV = {
    "RADAR_ADMIN_URL": ADMIN,
    "RADAR_INGEST_TOKEN": SECRETS["RADAR_INGEST_TOKEN"],
    "TELEGRAM_BOT_TOKEN": SECRETS["TELEGRAM_BOT_TOKEN"],
    "TELEGRAM_CHAT_ID": "42",
}
TEXT = StoryText(
    title="Quantum robots launch", summary="Quantum robots launch today.", dev_line="Try it."
)
DRAFT = Draft(fact_card=FactCard(what="Launch.", who=[], numbers=[], versions=[]), tr=TEXT, en=TEXT)


def llm(writes: list | None = None, risk: bool = True) -> FakeLLM:
    """Scores every candidate highly (with a risk flag: the story goes to review)."""

    class Scripted(FakeLLM):
        def parse(self, **kwargs):
            if kwargs["step"] == "score":
                lines = [x for x in kwargs["user"].splitlines() if x.startswith("[")]
                ids = [int(line[1 : line.index("]")]) for line in lines]
                flags = ["accusation"] if risk else []
                scores = [
                    Score(
                        cluster_id=i,
                        relevance=5,
                        novelty=5,
                        usefulness=5,
                        category="tooling",
                        risk_flags=flags,
                    )
                    for i in ids
                ]
                self._replies["score"] = [ScoreBatch(scores=scores)]
            return super().parse(**kwargs)

    return Scripted({"write": writes if writes is not None else [DRAFT] * 4})


class World:
    """Sources, the admin service and Telegram behind one MockTransport."""

    def __init__(self, now, admin=None, telegram=None):
        self.now = now
        self.admin = admin or self.accept
        self.telegram = telegram or (lambda r: httpx.Response(200, json={"ok": True}))
        self.requests: list[httpx.Request] = []
        self.kinds: list[str] = []
        self.sources_down = False

    @staticmethod
    def accept(request):
        uids = [s["uid"] for s in json.loads(request.content)["stories"]]
        return httpx.Response(200, json={"accepted": uids, "duplicates": []})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.sources_down and request.url.host.endswith(".test"):
            return httpx.Response(500)
        if request.url.host == "admin.example.com":
            return self.admin(request)
        if request.url.host == "api.telegram.org":
            return self.telegram(request)
        if request.url.path == "/feed":
            return httpx.Response(
                200, content=rss(request.url.host.removesuffix(".test"), self.now)
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=ARTICLE_HTML)

    def http(self, kind: str) -> httpx.Client:
        self.kinds.append(kind)
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def to(self, host: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host]

    def notices(self) -> list[str]:
        return [json.loads(r.content)["text"] for r in self.to("api.telegram.org")]


def daily(tmp_path, now, world, env=ENV, factory=None, sources=None, max_stories=2, **options):
    out = io.StringIO()
    code = run_daily(
        db_path=tmp_path / "r.db",
        sources_path=sources or write_sources(tmp_path),
        max_stories=max_stories,
        env=env,
        now=now,
        http=world.http,
        llm_factory=factory or (lambda meter: llm()),
        out=out,
        **options,
    )
    lines = out.getvalue().splitlines()
    assert len(lines) == 1
    return code, json.loads(lines[0])


def test_the_chain_collects_writes_pushes_and_notifies_about_a_review_story(tmp_path, now, capsys):
    world = World(now)
    code, summary = daily(tmp_path, now, world)
    assert code == 0
    assert summary["collected"]["sources_ok"] == 2 and summary["collected"]["new_items"] == 4
    assert summary["run"]["written"] == 2 and summary["run"]["review"] == 2
    assert summary["push"]["pushed"] == 2 and summary["push"]["rejected"] == []
    assert summary["review"] == 2 and summary["published"] == 0
    assert summary["failed_step"] is None and summary["cap_reached"] is False
    assert summary["mode"] == "normal"
    assert world.notices() == [
        "Radar · 19 Kas\n2 haber onayını bekliyor: https://admin.example.com/admin"
    ]
    assert capsys.readouterr().err == ""
    store = SqliteStore(str(tmp_path / "r.db"))
    try:
        assert store.unpushed_stories() == []
        assert store.last_run()["kind"] == "run"
    finally:
        store.close()


def test_a_quiet_published_run_sends_no_notice(tmp_path, now):
    world = World(now)
    code, summary = daily(tmp_path, now, world, factory=lambda meter: llm(risk=False))
    assert code == 0 and summary["published"] == 2 and summary["review"] == 0
    assert world.to("api.telegram.org") == []


def test_review_all_publishes_nothing_and_sends_every_story_to_review(tmp_path, now):
    world = World(now)
    code, summary = daily(
        tmp_path, now, world, factory=lambda meter: llm(risk=False), mode="review_all"
    )
    assert code == 0 and summary["mode"] == "review_all"
    assert summary["run"]["published"] == 0 and summary["run"]["review"] == 2
    assert summary["review"] == 2 and summary["published"] == 0
    sent = json.loads(world.to("admin.example.com")[0].content)["stories"]
    assert {s["status"] for s in sent} == {"review"}
    assert world.notices() == [
        "Radar · 19 Kas\n2 haber onayını bekliyor: https://admin.example.com/admin"
    ]


def test_collect_only_gathers_sources_and_writes_pushes_and_spends_nothing(tmp_path, now, capsys):
    uid = earlier_story(tmp_path, now)
    world = World(now)

    def never(meter):
        raise AssertionError("collect only must not build a model client")

    code, summary = daily(tmp_path, now, world, factory=never, mode="collect_only")
    assert code == 0 and summary["mode"] == "collect_only"
    assert summary["collected"]["sources_ok"] == 2 and summary["collected"]["new_items"] == 4
    assert summary["run"] is None and summary["push"] is None
    assert summary["review"] == 0 and summary["published"] == 0 and summary["waiting"] == 0
    assert summary["failed_step"] is None and summary["cap_reached"] is False
    # Nothing is sent anywhere but to the sources: no push, and a quiet run sends no notice.
    assert world.to("admin.example.com") == [] and world.to("api.telegram.org") == []
    assert world.kinds == ["sources"]
    assert capsys.readouterr().err == ""
    store = SqliteStore(str(tmp_path / "r.db"))
    try:
        assert store.last_run()["kind"] == "collect"
        assert store.last_run()["stats"]["llm_calls"] == 0
        assert [s.uid for s in store.unpushed_stories()] == [uid]  # left for the next run
        assert store.usage_since(now - timedelta(days=2)) == []
    finally:
        store.close()


def test_collect_only_with_every_source_down_exits_1_and_says_what_ran(tmp_path, now):
    world = World(now)
    world.sources_down = True
    code, summary = daily(tmp_path, now, world, factory=lambda meter: llm(), mode="collect_only")
    assert code == 1 and summary["run"] is None and summary["push"] is None
    (notice,) = world.notices()
    assert "Yalnızca kaynaklar toplandı; haber yazılmadı." in notice.splitlines()
    assert "2 kaynaktan 2'si okunamadı." in notice.splitlines()


def test_an_unknown_mode_is_refused_before_anything_runs(tmp_path, now):
    world = World(now)
    with pytest.raises(ValueError):
        daily(tmp_path, now, world, mode="everything")
    assert world.requests == []


def test_a_cap_reached_run_still_pushes_what_was_written_says_so_and_exits_0(tmp_path, now):
    world = World(now)
    writes = [DRAFT, BudgetExceeded("daily cap would be exceeded")]
    code, summary = daily(tmp_path, now, world, factory=lambda meter: llm(writes))
    assert code == 0
    assert summary["cap_reached"] is True and summary["failed_step"] is None
    assert summary["run"]["budget_stopped"] is True and summary["run"]["written"] == 1
    assert summary["push"]["pushed"] == 1 and summary["review"] == 1
    (notice,) = world.notices()
    assert "Günlük harcama sınırına ulaşıldı; kalan haberler yarına kaldı." in notice
    assert "1 haber onayını bekliyor" in notice


def earlier_story(tmp_path, now) -> str:
    store = SqliteStore(str(tmp_path / "r.db"), cli.MIGRATIONS)
    try:
        run = store.start_run("run", now - timedelta(days=1))
        cluster = store.create_cluster("earlier", now - timedelta(days=1))
        store.insert_story(
            cluster_id=cluster,
            run_id=run,
            status="review",
            reasons=["risk: regulation"],
            score=Score(cluster_id=cluster, relevance=3, novelty=3, usefulness=3, category="model"),
            draft=DRAFT,
            source_url="https://example.com/a",
            source_count=1,
            created_at=now - timedelta(days=1),
        )
        return store.unpushed_stories()[0].uid
    finally:
        store.close()


def test_a_failed_run_step_still_pushes_earlier_stories_and_exits_1(tmp_path, now):
    uid = earlier_story(tmp_path, now)
    world = World(now)

    def broken(meter):
        raise RuntimeError(f"model refused {SECRETS['ANTHROPIC_API_KEY']}")

    code, summary = daily(tmp_path, now, world, factory=broken)
    assert code == 1
    assert summary["failed_step"] == "run" and summary["error"] == "RuntimeError"
    # Delivered by this push, though written by an earlier run.
    assert summary["push"]["pushed"] == 1 and summary["review"] == 1
    sent = json.loads(world.to("admin.example.com")[0].content)["stories"]
    assert [s["uid"] for s in sent] == [uid]
    (notice,) = world.notices()
    assert notice.splitlines()[-1] == "Hata (run): RuntimeError"
    store = SqliteStore(str(tmp_path / "r.db"))
    try:
        assert store.last_run()["stats"]["error"] == "RuntimeError"
    finally:
        store.close()


def test_review_stories_of_an_earlier_run_delivered_now_are_counted_and_notified(tmp_path, now):
    uid = earlier_story(tmp_path, now)
    world = World(now)
    code, summary = daily(tmp_path, now, world, factory=lambda meter: llm(risk=False))
    assert code == 0
    assert summary["run"]["review"] == 0 and summary["run"]["published"] == 2
    assert summary["push"]["pushed"] == 3
    assert summary["review"] == 1 and summary["published"] == 2
    sent = json.loads(world.to("admin.example.com")[0].content)["stories"]
    assert uid in [s["uid"] for s in sent]
    assert world.notices() == [
        "Radar · 19 Kas\n"
        "1 haber onayını bekliyor: https://admin.example.com/admin\n"
        "2 haber otomatik yayımlandı"
    ]


def test_stories_already_pushed_before_this_run_are_not_counted_again(tmp_path, now):
    uid = earlier_story(tmp_path, now)
    store = SqliteStore(str(tmp_path / "r.db"))
    try:
        store.mark_pushed([uid], now - timedelta(hours=20))
    finally:
        store.close()
    world = World(now)
    code, summary = daily(tmp_path, now, world, factory=lambda meter: llm(risk=False))
    assert code == 0 and summary["review"] == 0 and summary["published"] == 2
    assert world.to("api.telegram.org") == []


def test_a_failed_push_counts_nothing_as_delivered(tmp_path, now):
    earlier_story(tmp_path, now)
    world = World(now, admin=lambda r: httpx.Response(500))
    code, summary = daily(tmp_path, now, world)
    assert code == 1 and summary["failed_step"] == "push"
    assert summary["review"] == 0 and summary["published"] == 0


def test_a_failed_notice_is_one_stderr_line_and_does_not_change_the_exit_code(
    tmp_path, now, capsys
):
    world = World(now, telegram=lambda r: httpx.Response(500, text=r.url.path))
    code, summary = daily(tmp_path, now, world)
    assert code == 0 and summary["review"] == 2
    err = capsys.readouterr().err
    assert err.splitlines() == ["notice failed: telegram: 500"]
    assert SECRETS["TELEGRAM_BOT_TOKEN"] not in err and "api.telegram.org" not in err


def test_a_failed_notice_after_a_failed_step_keeps_exit_1(tmp_path, now, capsys):
    def boom(request):
        raise httpx.ConnectError(f"no route to {request.url}", request=request)

    world = World(now, telegram=boom)
    code, _ = daily(tmp_path, now, world, factory=lambda meter: 1 / 0)
    assert code == 1
    assert capsys.readouterr().err.splitlines() == ["notice failed: telegram: ConnectError"]


def test_without_admin_settings_push_is_skipped_and_reported(tmp_path, now):
    world = World(now)
    env = {k: v for k, v in ENV.items() if k not in ("RADAR_ADMIN_URL", "RADAR_INGEST_TOKEN")}
    code, summary = daily(tmp_path, now, world, env=env)
    assert code == 0
    assert summary["push"] == {"skipped": True} and summary["admin_url"] is None
    assert summary["review"] == 0 and summary["run"]["review"] == 2
    assert summary["waiting"] == 2
    assert world.to("admin.example.com") == [] and "admin" not in world.kinds
    assert world.notices() == [
        "Radar · 19 Kas\nYönetim servisi ayarlı değil; 2 haber gönderilmeyi bekliyor."
    ]


@pytest.mark.parametrize("missing", ["RADAR_ADMIN_URL", "RADAR_INGEST_TOKEN"])
def test_a_skipped_push_counts_stories_of_earlier_runs_as_waiting(tmp_path, now, missing):
    earlier_story(tmp_path, now)
    world = World(now)
    world.sources_down = True  # nothing new is written today
    env = {k: v for k, v in ENV.items() if k != missing}
    code, summary = daily(tmp_path, now, world, env=env)
    assert code == 1  # no source could be read; the skipped push does not change that
    assert summary["push"] == {"skipped": True} and summary["waiting"] == 1
    (notice,) = world.notices()
    assert "Yönetim servisi ayarlı değil; 1 haber gönderilmeyi bekliyor." in notice


def test_a_skipped_push_with_nothing_waiting_stays_quiet(tmp_path, now):
    daily(tmp_path, now, World(now), factory=lambda meter: llm(risk=False))  # all sent
    world = World(now)  # the same items again: nothing new is written
    env = {k: v for k, v in ENV.items() if k != "RADAR_INGEST_TOKEN"}
    code, summary = daily(tmp_path, now, world, env=env)
    assert code == 0 and summary["push"] == {"skipped": True}
    assert summary["run"]["written"] == 0 and summary["waiting"] == 0
    assert world.to("api.telegram.org") == []


def test_a_refused_story_is_reported_and_exits_0(tmp_path, now):
    def refuse_first(request):
        uids = [s["uid"] for s in json.loads(request.content)["stories"]]
        if len(uids) == 2:
            return httpx.Response(
                400, json={"error": "invalid", "path": "stories.0.texts.tr.title"}
            )
        return World.accept(request)

    world = World(now, admin=refuse_first)
    code, summary = daily(tmp_path, now, world)
    assert code == 0
    assert len(summary["push"]["rejected"]) == 1 and summary["push"]["parked"] == 1
    assert summary["push"]["refused_paths"] == ["texts.tr.title"]
    assert summary["review"] == 1
    (notice,) = world.notices()
    assert "1 haberi yönetim servisi kabul etmedi (texts.tr.title)." in notice


def test_the_summary_line_is_json_and_contains_no_secret(tmp_path, now, capsys):
    leaky = f"bad {SECRETS['RADAR_INGEST_TOKEN']} {SECRETS['RADAR_STATE_KEY']} at {ADMIN}/x?y=1"
    world = World(now, admin=lambda r: httpx.Response(500, json={"error": leaky}))
    env = {**ENV, **SECRETS, "RADAR_SMTP_HOST": ""}
    out = io.StringIO()
    code = run_daily(
        db_path=tmp_path / "r.db",
        sources_path=write_sources(tmp_path),
        max_stories=2,
        env=env,
        now=now,
        http=world.http,
        llm_factory=lambda meter: llm(),
        out=out,
    )
    assert code == 1
    (line,) = out.getvalue().splitlines()
    summary = json.loads(line)
    assert summary["failed_step"] == "push"
    assert summary["error"].startswith("PushError: admin service answered 500")
    assert "/x?y=1" not in summary["error"]
    notices = " ".join(world.notices())
    seen = line + capsys.readouterr().err + notices
    for value in SECRETS.values():
        assert value not in seen
    for request in world.to("api.telegram.org"):
        assert SECRETS["RADAR_INGEST_TOKEN"] not in request.content.decode()


def test_collect_failure_stops_the_chain(tmp_path, now):
    world = World(now)

    def never(meter):
        raise AssertionError("the run step must not start")

    missing = str(tmp_path / "missing.yaml")
    code, summary = daily(tmp_path, now, world, factory=never, sources=missing)
    assert code == 1
    assert summary["failed_step"] == "collect" and summary["run"] is None
    assert summary["push"] is None and summary["collected"] == {}
    assert world.to("admin.example.com") == []
    (notice,) = world.notices()
    assert notice.splitlines()[-1].startswith("Hata (collect): ")


def test_cli_daily_passes_its_options(tmp_path, monkeypatch):
    import radar.daily

    seen: dict = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(radar.daily, "run_daily", fake)
    db = str(tmp_path / "d.db")
    argv = ["daily", "--db", db, "--sources", str(tmp_path / "s.yaml"), "--max-stories", "3"]
    assert cli.main(argv) == 0
    assert str(seen["db_path"]) == db and seen["max_stories"] == 3
    assert seen["out"] is sys.stdout and callable(seen["http"]) and callable(seen["llm_factory"])
    assert cli.main(["daily", "--db", db]) == 0
    assert seen["max_stories"] == 8 and seen["mode"] == "normal"
    assert cli.main(["daily", "--db", db, "--review-all", "--max-stories", "2"]) == 0
    assert seen["mode"] == "review_all" and seen["max_stories"] == 2
    assert cli.main(["daily", "--db", db, "--collect-only"]) == 0
    assert seen["mode"] == "collect_only" and seen["once"] is False
    assert cli.main(["daily", "--db", db, "--once"]) == 0
    assert seen["once"] is True and seen["mode"] == "normal"


def test_cli_daily_refuses_contradicting_options(tmp_path, monkeypatch, capsys):
    import radar.daily

    def fake(**kwargs):
        raise AssertionError("must not run")

    monkeypatch.setattr(radar.daily, "run_daily", fake)
    db = str(tmp_path / "d.db")
    with pytest.raises(SystemExit) as exc:
        cli.main(["daily", "--db", db, "--collect-only", "--review-all"])
    assert exc.value.code == 2
    capsys.readouterr()
    assert cli.main(["daily", "--db", db, "--collect-only", "--max-stories", "2"]) == 2
    assert "--collect-only writes no story" in capsys.readouterr().err


def test_daily_does_not_import_anthropic():
    code = (
        "import sys, radar.daily;"
        "sys.exit(1 if any(m.startswith('anthropic') for m in sys.modules) else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


@pytest.mark.parametrize("kind", ["admin", "telegram"])
def test_the_default_clients_never_follow_redirects(kind):
    with cli._daily_client(kind) as client:
        assert client.follow_redirects is False and client.timeout.read == 30


def test_every_source_failing_exits_1_but_still_pushes_and_notifies(tmp_path, now):
    uid = earlier_story(tmp_path, now)
    world = World(now)
    world.sources_down = True
    code, summary = daily(tmp_path, now, world)
    assert code == 1 and summary["failed_step"] is None
    assert summary["collected"]["sources_ok"] == 0 and summary["collected"]["sources_failed"] == 2
    assert summary["run"] is not None and summary["run"]["written"] == 0
    sent = json.loads(world.to("admin.example.com")[0].content)["stories"]
    assert [s["uid"] for s in sent] == [uid] and summary["push"]["pushed"] == 1
    (notice,) = world.notices()
    assert "2 kaynaktan 2'si okunamadı." in notice


def test_no_sources_configured_exits_1(tmp_path, now):
    empty = tmp_path / "empty.yaml"
    empty.write_text("sources: []\n", encoding="utf-8")
    world = World(now)
    code, summary = daily(tmp_path, now, world, sources=str(empty))
    assert code == 1 and summary["failed_step"] is None
    assert summary["collected"]["sources_ok"] == 0 and summary["push"]["pushed"] == 0


def test_the_summary_line_keeps_only_field_paths_of_refusals(tmp_path, now):
    odd = "stories.0." + "not a field path " * 9  # spaces, over 150 characters

    def refuse_first(request):
        uids = [s["uid"] for s in json.loads(request.content)["stories"]]
        if len(uids) == 2:
            return httpx.Response(400, json={"error": "invalid", "path": odd})
        return World.accept(request)

    world = World(now, admin=refuse_first)
    out = io.StringIO()
    code = run_daily(
        db_path=tmp_path / "r.db",
        sources_path=write_sources(tmp_path),
        max_stories=2,
        env=ENV,
        now=now,
        http=world.http,
        llm_factory=lambda meter: llm(),
        out=out,
    )
    assert code == 0
    summary = json.loads(out.getvalue())
    assert len(summary["push"]["rejected"]) == 1 and summary["push"]["refused_paths"] == []
    assert "not a field path" not in out.getvalue()


def test_the_admin_address_is_shown_as_its_origin_only(tmp_path, now):
    env = {**ENV, "RADAR_ADMIN_URL": "https://user:pass@admin.example.com/x?y=1#z"}
    world = World(now)
    out = io.StringIO()
    code = run_daily(
        db_path=tmp_path / "r.db",
        sources_path=write_sources(tmp_path),
        max_stories=2,
        env=env,
        now=now,
        http=world.http,
        llm_factory=lambda meter: llm(),
        out=out,
    )
    assert code == 0
    line = out.getvalue()
    assert json.loads(line)["admin_url"] == "https://admin.example.com"
    (notice,) = world.notices()
    assert "2 haber onayını bekliyor: https://admin.example.com/admin" in notice
    for text in (line, notice):
        assert "user" not in text and "pass" not in text and "y=1" not in text


def test_an_interruption_finishes_the_run_record_and_propagates(tmp_path, now):
    world = World(now)

    def interrupted(meter):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_daily(
            db_path=tmp_path / "r.db",
            sources_path=write_sources(tmp_path),
            max_stories=2,
            env=ENV,
            now=now,
            http=world.http,
            llm_factory=interrupted,
            out=io.StringIO(),
        )
    store = SqliteStore(str(tmp_path / "r.db"))
    try:
        run = store.last_run()
    finally:
        store.close()
    assert run["finished_at"] is not None and run["stats"]["error"] == "KeyboardInterrupt"
    assert run["stats"]["sources_ok"] == 2


@pytest.mark.parametrize(
    "channels",
    [{}, {"TELEGRAM_BOT_TOKEN": "123456:test-bot-token"}, {"TELEGRAM_CHAT_ID": "42"}],
    ids=["none", "token-only", "chat-only"],
)
def test_a_needed_notice_without_a_channel_says_so_on_stderr(tmp_path, now, capsys, channels):
    env = {"RADAR_ADMIN_URL": ADMIN, "RADAR_INGEST_TOKEN": "test-ingest-token", **channels}
    world = World(now)
    code, summary = daily(tmp_path, now, world, env=env)
    assert code == 0 and summary["review"] == 2
    assert world.to("api.telegram.org") == []
    assert capsys.readouterr().err.splitlines() == ["notice needed but no channel is configured"]


def test_once_skips_a_day_that_already_ran_and_writes_nothing(tmp_path, now):
    world = World(now)
    code, first = daily(tmp_path, now, world, once=True)
    assert code == 0 and first["skipped"] is False and first["run"]["written"] == 2
    world2 = World(now)

    def no_model(meter):
        raise AssertionError("no model client on a skipped day")

    code, again = daily(tmp_path, now + timedelta(hours=2), world2, factory=no_model, once=True)
    assert code == 0 and again["skipped"] is True
    assert again["run"] is None and again["collected"] == {}
    assert world2.to("api.telegram.org") == []
    assert all(not r.url.host.endswith(".test") for r in world2.requests)


def test_once_still_pushes_what_an_earlier_run_left_unsent(tmp_path, now):
    down = World(now, admin=lambda r: httpx.Response(503))
    code, first = daily(tmp_path, now, down, once=True)
    assert code == 1 and first["failed_step"] == "push"
    world = World(now)
    code, again = daily(tmp_path, now + timedelta(hours=1), world, once=True)
    assert code == 0 and again["skipped"] is True and again["push"]["pushed"] == 2
    assert again["review"] == 2


def test_once_runs_again_after_a_day_with_every_source_down(tmp_path, now):
    world = World(now)
    world.sources_down = True
    code, first = daily(tmp_path, now, world, once=True)
    assert code == 1
    code, again = daily(tmp_path, now + timedelta(hours=1), World(now), once=True)
    assert code == 0 and again["skipped"] is False and again["run"]["written"] == 2


def test_without_once_a_second_run_the_same_day_is_not_skipped(tmp_path, now):
    daily(tmp_path, now, World(now))
    code, again = daily(tmp_path, now + timedelta(hours=1), World(now))
    assert again["skipped"] is False and again["collected"] != {}
