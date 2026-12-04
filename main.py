import asyncio
import sys

sys.stdout.reconfigure(encoding="utf-8")

from bot import main  # noqa: E402

if __name__ == "__main__":
    asyncio.run(main())
