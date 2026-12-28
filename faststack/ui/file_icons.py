"""File icons and type names for Qt's own file dialog, from file names alone."""

import logging
from functools import lru_cache

from PySide6.QtCore import QFileInfo, QMimeDatabase
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileIconProvider

log = logging.getLogger(__name__)


class NameOnlyIconProvider(QFileIconProvider):
    """Describes files without opening them.

    Qt's default provider reads up to 16 KB of every file whose name does not
    give its type away, hidden files included, as soon as a folder is shown. In
    a home folder that means files such as ~/.git-credentials, which security
    monitors rightly treat as theft, and on a network drive it is slow.

    Qt calls icon() and type() from the dialog's scanning thread. Both have to
    be overridden: each one reads the file by itself.
    """

    def __init__(self) -> None:
        super().__init__()
        self._mime_database = QMimeDatabase()

    def _mime_type(self, info: QFileInfo):
        return self._mime_database.mimeTypeForFile(
            info, QMimeDatabase.MatchMode.MatchExtension
        )

    def icon(self, source) -> QIcon:
        # source is an IconType for the dialog's generic icons
        if not isinstance(source, QFileInfo) or source.isDir():
            return super().icon(source)
        themed = QIcon.fromTheme(self._mime_type(source).iconName())
        if not themed.isNull():
            return themed
        return super().icon(QFileIconProvider.IconType.File)

    def type(self, info: QFileInfo) -> str:
        if info.isDir():
            return super().type(info)
        return self._mime_type(info).comment()


@lru_cache(maxsize=1)
def name_only_icon_provider() -> NameOnlyIconProvider:
    """The shared provider. A dialog does not own its provider, so keep it alive."""
    return NameOnlyIconProvider()
