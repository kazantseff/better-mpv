"""Container types used by the QML interface."""

from typing import cast

# Qt accepts type names for container types. Its Python stubs only describe classes.
QVARIANT_MAP = cast(type, "QVariantMap")
QVARIANT_LIST = cast(type, "QVariantList")
QSTRING_LIST = cast(type, "QStringList")
