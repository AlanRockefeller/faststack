"""A card taken out of the iNaturalist upload turns its photos' batch flag off."""

from pathlib import Path
from types import SimpleNamespace

from faststack.app import AppController


def _fake_app(n, batches, catalogue=None):
    paths = [Path(f"/photos/IMG_{i}.ORF") for i in range(n)]
    finalized = []
    app = SimpleNamespace(
        batches=[list(b) for b in batches],
        _inat_upload_catalogue=catalogue or {},
        _path_to_index={AppController._key(p): i for i, p in enumerate(paths)},
        _key=AppController._key,
        update_status_message=lambda *a, **k: None,
    )
    app._get_batch_indices = lambda: {
        i for start, end in app.batches for i in range(start, end + 1)
    }

    def finalize(**kwargs):
        finalized.append(kwargs)
        return True

    app._finalize_batch_state = finalize
    return app, paths, finalized


def test_dropped_photos_split_their_batch_ranges():
    # Sent as developed JPGs; the catalogue maps them back to the originals.
    app, paths, finalized = _fake_app(10, [[1, 6], [8, 9]])
    sent = {f"/photos/IMG_{i}-developed.jpg": paths[i] for i in range(10)}
    app._inat_upload_catalogue = sent
    AppController._on_inat_photos_dropped(
        app,
        [
            "/photos/IMG_3-developed.jpg",
            "/photos/IMG_4-developed.jpg",
            "/photos/IMG_9-developed.jpg",
        ],
    )
    assert app.batches == [[1, 2], [5, 6], [8, 8]]
    assert finalized == [{"reapply_filter": True}]


def test_unbatched_or_hidden_photos_change_nothing():
    app, paths, finalized = _fake_app(5, [])
    # Opened on the current image alone, and one that a filter hides.
    AppController._on_inat_photos_dropped(app, [str(paths[2]), "/elsewhere/x.jpg"])
    assert app.batches == [] and finalized == []
