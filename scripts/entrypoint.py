"""The start of the packaged program, which is also every helper process it needs."""

import sys

if sys.argv[1:] == ["--helper"]:
    from flowcodr.helpers import serve

    raise SystemExit(serve())
if sys.argv[1:] == ["--watch"]:
    from flowcodr.debugger import serve

    raise SystemExit(serve())

from flowcodr.app import main

raise SystemExit(main())
