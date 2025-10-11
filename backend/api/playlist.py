from fastapi import APIRouter

router = APIRouter()

@router.get("/playlist/{pid}")
def get_playlist(pid: str):
    return {"playlist": pid, "tracks": []}

@router.post("/playlist/{pid}/add")
def add_track(pid: str):
    return {"ok": True, "msg": "Song added (placeholder)"}

@router.post("/playlist/{pid}/remove")
def remove_track(pid: str):
    return {"ok": True, "msg": "Song removed (placeholder)"}

@router.post("/playlist/{pid}/clear")
def clear_playlist(pid: str):
    return {"ok": True, "msg": "Playlist cleared (placeholder)"}
