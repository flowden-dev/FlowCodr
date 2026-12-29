import sys

if sys.argv[1:] == ["--helper"]:
    from flowcodr.helpers import serve

    raise SystemExit(serve())

from flowcodr.app import main

raise SystemExit(main())
