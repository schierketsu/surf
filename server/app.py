"""FastAPI entry point. Run one worker because board presence lives in memory."""

from runtime import app
from documents import router as documents_router
from auth_routes import router as auth_router
from folder_routes import router as folders_router
from board_routes import router as boards_router
from presence import router as presence_router

app.include_router(documents_router)
app.include_router(auth_router)
app.include_router(folders_router)
app.include_router(boards_router)
app.include_router(presence_router)
