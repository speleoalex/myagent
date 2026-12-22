"""The readers of the ``file_read`` tool (app/readers.py) from the Tools area: the
list, and deleting one of the user's. Readers are found by scanning at every
read, so nothing here needs a restart, and there is no endpoint that writes
one: a reader is code, written by hand, by an agent or by an add-on."""
import asyncio

from fastapi import APIRouter, HTTPException

from app import config, readers

router = APIRouter()


@router.get("")
async def list_readers():
    return {"readers": await asyncio.to_thread(readers.inventory),
            "dir": str(config.READERS_DIR)}


@router.delete("/{name}")
async def delete_reader(name: str):
    """Delete a reader of your own; a bundled one it replaced reads again."""
    folder = readers.user_folder(name)
    if folder is None:
        raise HTTPException(404, f"Reader not found among yours: {name}")
    await asyncio.to_thread(readers.remove, folder)
    return {"ok": True}
