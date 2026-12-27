"""Codex identification in the iNaturalist uploader: the CLI plumbing (with a
stand-in `codex` script), the photos it is sent, and the controller's cards."""

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

from faststack.config import config  # noqa: E402
from faststack.inat import codex_identification as codex  # noqa: E402
from faststack.inat import controller as ctl  # noqa: E402
from faststack.inat.credentials import CredentialStore  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QCoreApplication.instance() or QCoreApplication([])
    yield app


ANSWER = {
    "name": "Amanita muscaria",
    "rank": "Species",
    "evidence": "Red cap with white warts.",
    "alternatives": ["Amanita pantherina: brown cap"],
    "missing_evidence": "Spore print",
    "id_comment": "Red cap and white warts, unlike the brown A. pantherina.",
    "lookalike_names": ["Amanita pantherina"],
    "zoom_requests": [
        {"photo": 1, "left": 0.4, "top": 0.4, "width": 0.2, "height": 0.2,
         "feature": "warts"}
    ],
}


def _identification(name="Amanita muscaria", comment="Unlike A. pantherina."):
    return codex.CodexIdentification(name, "species", "Evidence.", (), "", comment)


def _conversation(photos, identification=None):
    return codex.CodexConversation(
        tuple(photos),
        (
            codex.CodexIdentificationTurn(
                "PROMPT",
                codex.CodexRunOptions("m", "medium"),
                identification or _identification(),
            ),
        ),
    )


# ----------------------------------------------------------------------
# The service


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX stand-in script")
def test_cli_gets_pixels_only_and_its_answer_is_parsed(tmp_path):
    """A stand-in `codex` records how it was called and answers like the CLI."""
    record = tmp_path / "call.json"
    script = tmp_path / "codex"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, shutil, sys\n"
        "args = sys.argv[1:]\n"
        "out = args[args.index('--output-last-message') + 1]\n"
        "images = [args[i + 1] for i, a in enumerate(args) if a == '--image']\n"
        "for n, image in enumerate(images):\n"
        f"    shutil.copy(image, {str(tmp_path)!r} + f'/sent-{{n}}.jpg')\n"
        f"json.dump({{'args': args, 'prompt': sys.stdin.read()}}, open({str(record)!r}, 'w'))\n"
        f"json.dump({ANSWER!r}, open(out, 'w'))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)

    photo = tmp_path / "IMG_1.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90° CW to view
    exif[0x8825] = {2: (37.0, 46.0, 0.0)}  # a GPS block
    from PIL import ImageCms

    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (4000, 3000), (200, 30, 30)).save(
        photo, exif=exif.tobytes(), icc_profile=srgb
    )

    observation = codex.CodexObservation(
        (photo,), "2026-10-20", 37.7749, -122.4194, True, 12, "Under pine"
    )
    conversation = codex.identify_with_codex(
        str(script), observation, codex.CodexCancellation(),
        codex.CodexRunOptions("gpt-x", "medium"),
    )
    ident = conversation.identification
    assert ident.name == "Amanita muscaria"
    assert ident.headline() == "Amanita muscaria (Species)"
    assert ident.reasoning() == ANSWER["id_comment"]
    assert len(ident.zoom_requests) == 1

    call = json.loads(record.read_text())
    args = call["args"]
    assert args[:2] == ["-a", "never"] and "--ephemeral" in args
    assert "--model=gpt-x" in args
    assert 'model_reasoning_effort="medium"' in args
    # The exact location, to be kept out of the comment (geoprivacy).
    assert "[37.7749, -122.4194]" in call["prompt"]
    assert "Hidden by the observer" in call["prompt"]
    assert '"reported_location_accuracy_meters": 12' in call["prompt"]
    assert "Under pine" in call["prompt"]

    with Image.open(tmp_path / "sent-0.jpg") as sent:
        assert sent.size == (1200, 1600)  # upright, at most 1600 px
        assert not sent.getexif()  # no GPS, no camera data
        assert "icc_profile" not in sent.info


def test_crop_rectangle_pads_and_stays_in_bounds():
    request = codex.CodexZoomRequest(1, 0.9, 0.9, 0.3, 0.3, "gills")
    x, y, w, h = codex.crop_rectangle(1000, 800, request)
    assert x + w <= 1000 and y + h <= 800
    assert w >= 200 and h >= 200
    bad = codex.CodexZoomRequest(1, float("nan"), 0, 0.1, 0.1, "")
    assert codex.crop_rectangle(1000, 800, bad) is None


def test_default_options_pick_newest_sol(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert codex.default_codex_options(codex.codex_models()) == codex.CodexRunOptions(
        "", ""
    )

    def model(slug, **extra):
        return {
            "slug": slug,
            "visibility": extra.get("visibility", "list"),
            "input_modalities": extra.get("modalities", ["text", "image"]),
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
            "default_reasoning_level": "low",
        }

    (tmp_path / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    model("gpt-6.3-sol"),
                    model("gpt-6.10-sol"),
                    model("gpt-7-sol", modalities=["text"]),
                    model("gpt-8-sol", visibility="hide"),
                ]
            }
        )
    )
    assert codex.default_codex_options(codex.codex_models()) == codex.CodexRunOptions(
        "gpt-6.10-sol", "medium"
    )


def test_refine_without_candidates_says_why():
    observation = codex.CodexObservation((), latitude=1.0, longitude=2.0)
    records = codex.local_record_counts(
        observation, _identification(name=""), None, codex.CodexCancellation()
    )
    assert "no candidate" in records.summary()


def test_local_records_ask_inaturalist_near_the_observation():
    from faststack.inat.http import HttpClient, HttpResponse
    from faststack.inat.inat_client import INatClient

    urls = []

    def transport(method, url, headers, body, timeout):
        urls.append(url)
        if "taxa/autocomplete" in url:
            q = url.split("q=", 1)[1].split("&", 1)[0].replace("+", " ")
            rank = "genus" if " " not in q else "species"
            row = {"id": len(q), "name": q, "rank": rank}
            return HttpResponse(200, {}, json.dumps({"results": [row]}).encode())
        if "species_counts" in url:
            rows = [{"count": 9, "taxon": {"name": "Amanita phalloides"}}]
            return HttpResponse(200, {}, json.dumps({"results": rows}).encode())
        return HttpResponse(200, {}, b'{"total_results": 42, "results": []}')

    client = INatClient("", HttpClient("test", transport=transport))
    observation = codex.CodexObservation((), latitude=37.77123, longitude=-122.45)
    records = codex.local_record_counts(
        observation, _identification(), client, codex.CodexCancellation()
    )
    summary = records.summary()
    assert "Amanita muscaria (species): 42 verifiable records" in summary
    assert "Most-recorded Amanita species" in summary
    assert "Amanita phalloides: 9 verifiable records" in summary
    counts = [u for u in urls if "/observations?" in u]
    assert counts and "lat=37.771" in counts[0] and "radius=100" in counts[0]
    assert "per_page=0" in counts[0] and "verifiable=true" in counts[0]


# ----------------------------------------------------------------------
# The controller


def _photos(tmp_path, n):
    paths = []
    for i in range(n):
        p = tmp_path / f"IMG_{i}.jpg"
        exif = Image.Exif()
        exif[0x0132] = f"2026:11:01 10:{i:02d}:00"
        Image.new("RGB", (64, 48), (i * 40, 90, 50)).save(p, exif=exif.tobytes())
        paths.append(str(p))
    return paths


@pytest.fixture
def uploader(qapp, tmp_path, monkeypatch):
    up = ctl.INatUploadController(config, user_agent="test")
    up._credentials = CredentialStore(fallback_dir=tmp_path / "secrets")
    up._credentials._keyring_checked = True
    up._credentials._keyring = None
    up._history = ctl.GroupingHistory(None)
    up._lookup_taxon = lambda card: None  # no iNaturalist calls
    up._codex_path = "/usr/bin/codex"
    monkeypatch.setattr(codex, "find_codex", lambda: "/usr/bin/codex")
    monkeypatch.setattr(codex, "codex_models", lambda: ())
    yield up
    up.shutdown()


def _wait(qapp, up, seconds=5.0):
    deadline = time.time() + seconds
    while up._codex_inflight and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()


def test_codex_answer_fills_the_name_and_the_button_opens_codex(
    qapp, uploader, tmp_path, monkeypatch
):
    seen = []

    def identify(executable, observation, cancel, options):
        seen.append(observation)
        return _conversation(observation.photos)

    monkeypatch.setattr(codex, "identify_with_codex", identify)
    assert uploader.open(_photos(tmp_path, 2))
    card = uploader.cards.cards[0]
    uploader.setDescription(card.id, "On a log")
    uploader.identifyCardWithCodex(card.id)
    assert uploader.card_value(card, "codexState") == "running"
    _wait(qapp, uploader)

    assert uploader.card_value(card, "codexState") == "ready"
    assert uploader.card_value(card, "codexName") == "Amanita muscaria (species)"
    assert card.chosen_name == "Amanita muscaria"  # just the name...
    assert card.description == "On a log"  # ...no text
    assert seen[0].notes == "On a log"
    assert len(seen[0].photos) == 2

    chat = uploader.codexChat(card.id)
    assert chat["hasConversation"] and chat["nameApplied"]
    assert not chat["reasoningApplied"]
    uploader.applyCodexReasoning(card.id)
    assert card.description == "On a log Unlike A. pantherina. (Suggested by Codex.)"
    uploader.applyCodexReasoning(card.id)  # never twice
    assert card.description.count("Unlike") == 1


def test_follow_up_answer_waits_for_apply(qapp, uploader, tmp_path, monkeypatch):
    monkeypatch.setattr(
        codex, "identify_with_codex", lambda e, o, c, opt: _conversation(o.photos)
    )

    def follow_up(executable, conversation, question, cancel, options, observation):
        turn = codex.CodexIdentificationTurn(
            "P2", options, _identification("Amanita pantherina"), question, "Brown."
        )
        return codex.CodexConversation(
            conversation.photos, (*conversation.turns, turn)
        )

    monkeypatch.setattr(codex, "follow_up_with_codex", follow_up)
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    uploader.askCodex(card.id, "The cap is brown", "m", "low")
    _wait(qapp, uploader)
    assert card.codex.identification.name == "Amanita pantherina"
    assert card.chosen_name == "Amanita muscaria"  # the follow-up is not applied
    chat = uploader.codexChat(card.id)
    assert [e["who"] for e in chat["transcript"]] == [
        "Codex · m · medium", "You", "Codex · m · low"
    ]
    assert "Updated identification" in chat["transcript"][-1]["text"]
    uploader.applyCodexName(card.id)
    assert card.chosen_name == "Amanita pantherina"


def test_codex_answer_survives_a_split_and_merge(qapp, uploader, tmp_path, monkeypatch):
    calls = []

    def identify(executable, observation, cancel, options):
        calls.append(observation)
        return _conversation(observation.photos)

    monkeypatch.setattr(codex, "identify_with_codex", identify)
    assert uploader.open(_photos(tmp_path, 2))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    uploader.splitCard(card.id, 2)
    assert all(c.codex is None for c in uploader.cards.cards)
    for c in uploader.cards.cards:
        uploader.toggleSelected(c.id)
    uploader.mergeSelected()
    merged = uploader.cards.cards[0]
    assert merged.codex is not None
    assert merged.chosen_name == "Amanita muscaria"
    uploader.identifyAllWithCodex()  # already identified: nothing sent
    _wait(qapp, uploader)
    assert len(calls) == 1


def test_recreated_card_gets_the_applied_name_not_an_unapplied_one(
    qapp, uploader, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        codex, "identify_with_codex", lambda e, o, c, opt: _conversation(o.photos)
    )

    def refine(executable, observation, conversation, client, cancel, options):
        turn = codex.CodexIdentificationTurn(
            "P2", options, _identification("Amanita pantherina"), "Refine ID.", "."
        )
        return codex.CodexConversation(conversation.photos, (*conversation.turns, turn))

    monkeypatch.setattr(codex, "refine_id_with_codex", refine)
    assert uploader.open(_photos(tmp_path, 2))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    uploader.refineCodex(card.id, "m", "low")
    _wait(qapp, uploader)

    def split_and_merge():
        uploader.splitCard(uploader.cards.cards[0].id, 2)
        for c in uploader.cards.cards:
            uploader.toggleSelected(c.id)
        uploader.mergeSelected()
        return uploader.cards.cards[0]

    merged = split_and_merge()
    assert merged.codex.identification.name == "Amanita pantherina"
    assert merged.chosen_name == "Amanita muscaria"  # Refine was never applied
    uploader.applyCodexName(merged.id)
    assert split_and_merge().chosen_name == "Amanita pantherina"


def test_cancel_drops_the_answer(qapp, uploader, tmp_path, monkeypatch):
    import threading

    release = threading.Event()

    def identify(executable, observation, cancel, options):
        release.wait(5)
        return _conversation(observation.photos)

    monkeypatch.setattr(codex, "identify_with_codex", identify)
    delivered = []
    uploader._codexDone.connect(lambda *args: delivered.append(args))
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    uploader.cancelIdentify()  # the dialog closed
    assert uploader.card_value(card, "codexState") == ""
    release.set()
    deadline = time.time() + 5
    while not delivered and time.time() < deadline:  # the stale answer arrives
        qapp.processEvents()
        time.sleep(0.01)
    assert delivered and delivered[0][3] is not None  # an answer, not an error
    assert card.codex is None and card.chosen_name == ""


def test_error_is_shown_on_the_card(qapp, uploader, tmp_path, monkeypatch):
    def identify(executable, observation, cancel, options):
        raise codex.CodexIdentificationError("Codex timed out.")

    monkeypatch.setattr(codex, "identify_with_codex", identify)
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    assert uploader.card_value(card, "codexState") == "error"
    assert uploader.card_value(card, "codexError") == "Codex timed out."


def test_without_the_cli_nothing_is_sent(qapp, uploader, tmp_path, monkeypatch):
    monkeypatch.setattr(codex, "find_codex", lambda: None)
    uploader.refreshCodex()
    assert not uploader.codexAvailable
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    assert not uploader._codex_inflight
    assert "Install the Codex CLI" in uploader.card_value(card, "codexError")


def test_a_name_chosen_while_codex_works_is_kept(qapp, uploader, tmp_path, monkeypatch):
    import threading

    release = threading.Event()

    def identify(executable, observation, cancel, options):
        release.wait(5)
        return _conversation(observation.photos)

    monkeypatch.setattr(codex, "identify_with_codex", identify)
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    uploader.setChosenName(card.id, "Boletus edulis", "species")
    release.set()
    _wait(qapp, uploader)
    assert card.chosen_name == "Boletus edulis"
    assert card.codex is not None  # still offered in the chat
    assert not uploader.codexChat(card.id)["nameApplied"]


def test_upload_leaves_out_a_card_waiting_for_its_first_codex_answer(
    qapp, uploader, tmp_path, monkeypatch
):
    import threading

    release = threading.Event()
    monkeypatch.setattr(
        codex,
        "identify_with_codex",
        lambda e, o, c, opt: (release.wait(5), _conversation(o.photos))[1],
    )
    from faststack.inat.credentials import INAT_TOKEN

    uploader._credentials.set(INAT_TOKEN, "a.b.c")
    uploader._token_seconds_left = lambda: -1
    started = []
    monkeypatch.setattr(
        uploader._executor, "submit", lambda fn, *a, **k: started.append(fn)
    )
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    uploader.uploadAll()
    assert card.status == ctl.STATUS_PENDING and not started
    release.set()
    _wait(qapp, uploader)
    uploader.uploadAll()  # answered: now it goes, with Codex's name
    assert started and card.chosen_name == "Amanita muscaria"


def test_refine_lookups_use_the_exact_location():
    seen = []

    class Client:
        def resolve_taxon(self, name, rank=""):
            from faststack.inat.inat_client import Taxon

            return Taxon(1, name, "species")

        def observation_count_near(self, taxon_id, lat, lng, radius):
            seen.append((lat, lng))
            return 3

        def species_counts_near(self, *args):
            return []

    observation = codex.CodexObservation(
        (), latitude=37.7749, longitude=-122.4194, obscured=True
    )
    codex.local_record_counts(
        observation, _identification(), Client(), codex.CodexCancellation()
    )
    assert seen == [(37.7749, -122.4194)]


def test_login_kept_in_the_keyring_is_found(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert codex._credentials_store() == ""
    (tmp_path / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n')
    assert codex._credentials_store() == "keyring"


def test_missing_counts_are_not_zero():
    from faststack.inat.http import HttpClient, HttpResponse
    from faststack.inat.inat_client import INatClient

    def transport(method, url, headers, body, timeout):
        if "species_counts" in url:
            rows = [{"count": None, "taxon": {"name": "A b"}},
                    {"count": 0, "taxon": {"name": "A c"}}]
            return HttpResponse(200, {}, json.dumps({"results": rows}).encode())
        return HttpResponse(200, {}, b"{}")

    client = INatClient("", HttpClient("test", transport=transport))
    with pytest.raises(ValueError):
        client.observation_count_near(1, 1.0, 2.0, 100)
    assert client.species_counts_near(1, 1.0, 2.0, 100, 15) == [("A c", 0)]


def test_start_over_uses_the_chat_model(qapp, uploader, tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr(
        codex,
        "identify_with_codex",
        lambda e, o, c, opt: (used.append(opt), _conversation(o.photos))[1],
    )
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    uploader.restartCodex(card.id, "gpt-x", "high")
    _wait(qapp, uploader)
    assert used == [codex.CodexRunOptions("", ""), codex.CodexRunOptions("gpt-x", "high")]


def test_follow_up_sends_the_cards_context_as_it_is_now(monkeypatch):
    # The first answer was for a card in California; its location and notes
    # were corrected since. A follow-up gives Codex the corrected context.
    sent = []

    def ask(executable, folder, attachments, prompt, options, cancelled, **kw):
        sent.append(prompt)
        return kw["current"], "Noted."

    monkeypatch.setattr(codex, "_ask_codex", ask)
    california = codex.CodexObservation((), latitude=37.77, longitude=-122.42)
    oregon = codex.CodexObservation(
        (), latitude=44.05, longitude=-123.09, notes="Under Douglas fir"
    )
    first = codex.CodexConversation(
        (),
        (
            codex.CodexIdentificationTurn(
                codex._build_prompt(california, 0),
                codex.CodexRunOptions("m", "medium"),
                _identification(),
            ),
        ),
    )
    options = codex.CodexRunOptions("m", "low")
    later = codex.follow_up_with_codex(
        "codex", first, "Any look-alikes?", codex.CodexCancellation(), options, oregon
    )
    assert "[44.05, -123.09]" in sent[0] and "Douglas fir" in sent[0]
    assert "-122.4" not in sent[0]
    # The first turn's record of what was sent is unchanged.
    assert "-122.4" in later.turns[0].prompt
    # With no observation, the first prompt is still the context.
    codex.follow_up_with_codex(
        "codex", first, "And now?", codex.CodexCancellation(), options
    )
    assert "-122.4" in sent[1]


def test_ask_codex_uses_the_cards_current_location(
    qapp, uploader, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        codex, "identify_with_codex", lambda e, o, c, opt: _conversation(o.photos)
    )
    seen = []

    def follow_up(executable, conversation, question, cancel, options, observation):
        seen.append(observation)
        return conversation

    monkeypatch.setattr(codex, "follow_up_with_codex", follow_up)
    assert uploader.open(_photos(tmp_path, 1))
    card = uploader.cards.cards[0]
    uploader.identifyCardWithCodex(card.id)
    _wait(qapp, uploader)
    uploader.setLocation(card.id, 44.05, -123.09, 30)
    uploader.askCodex(card.id, "Any look-alikes?", "m", "low")
    _wait(qapp, uploader)
    assert (seen[0].latitude, seen[0].longitude) == (44.05, -123.09)
