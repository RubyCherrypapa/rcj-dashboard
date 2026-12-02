"""로컬 미리보기 전용 실행기 (배포에는 쓰지 않음).

같은 주소에서 화면(정적 파일)과 API 를 함께 내보내 브라우저로 전체 흐름을
확인할 때 사용합니다.

    JAMPAN_DB=./dev.db ADMIN_PIN=0514 python preview.py
    → http://127.0.0.1:8099
"""
import os
import pathlib
import sys

from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(pathlib.Path(__file__).parent / "server"))
import server  # noqa: E402

ROOT = pathlib.Path(__file__).parent
server.app.mount("/", StaticFiles(directory=str(ROOT), html=True), name="static")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        server.app,
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8099")),
        log_level="info",
    )
