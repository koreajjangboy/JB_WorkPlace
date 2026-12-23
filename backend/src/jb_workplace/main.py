import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import router
from .booknarae_api import router as booknarae_router
from .calendar_api import router as calendar_router
from .config import get_settings
from .runner import recover_orphans
from .sync import run_scan
from .project_changes_api import router as project_changes_router
from .tasks_api import router as tasks_router
from .usage_api import router as usage_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def _scan_forever() -> None:
    """시작할 때 한 번, 그 뒤로는 정해진 간격으로 스캔한다. 한 번 실패해도 다음 스캔은 계속한다."""
    while True:
        try:
            run_scan()
        except Exception:
            log.exception("자동 스캔 실패")
        minutes = get_settings().scan_interval_minutes
        if minutes <= 0:
            return
        time.sleep(minutes * 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        recover_orphans()
    except Exception:
        log.exception("중단된 실행 정리 실패")
    threading.Thread(target=_scan_forever, daemon=True).start()
    from .takeout import watch_forever

    threading.Thread(target=watch_forever, daemon=True).start()  # Gemini 앱 Takeout 폴더 확인
    from .billing import watch_forever as watch_billing

    threading.Thread(target=watch_billing, daemon=True).start()  # Google Cloud 결제 내보내기
    from .openai_usage import watch_forever as watch_openai

    threading.Thread(target=watch_openai, daemon=True).start()  # OpenAI 조직 사용량
    from .runway_usage import watch_forever as watch_runway

    threading.Thread(target=watch_runway, daemon=True).start()  # Runway API 사용량
    yield


app = FastAPI(title="JB WorkPlace", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
app.include_router(tasks_router)
app.include_router(project_changes_router)
app.include_router(usage_router)
app.include_router(calendar_router)
app.include_router(booknarae_router)
