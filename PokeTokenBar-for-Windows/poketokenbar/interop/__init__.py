"""Cross-platform interoperability layer.

Everything in this package is shared-specification code: the portable save
format, the event ledger, reconciliation, the trade and sync protocols and the
crypto underneath them. Each module has a byte-for-byte counterpart in the macOS
app's `PokeTokenBarKit` target, and the two are pinned together by the JSON
vectors in `fixtures/`.

Nothing here imports tkinter, pystray or PIL, so it can be exercised headlessly.
"""
