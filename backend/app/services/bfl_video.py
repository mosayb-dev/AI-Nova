import asyncio
import inspect
import os
import time
from urllib.parse import urlparse

import httpx


BFL_VIDEO_URL = "https://api.bfl.ai/v1/flux-3.1-video"
ALLOWED_POLL_HOSTS = {
    "api.bfl.ai",
    "api.eu.bfl.ai",
    "api.us.bfl.ai",
}


class BFLVideoError(RuntimeError):
    pass


class BFLVideoAuthorizationError(BFLVideoError):
    pass


def _api_key():
    return os.getenv("BFL_API_KEY", "").strip()


def _validate_poll_url(url):
    if not isinstance(url, str) or not url:
        raise BFLVideoError("آدرس پیگیری ویدئو نامعتبر است.")

    parsed = urlparse(url)

    if parsed.scheme != "https":
        raise BFLVideoError("آدرس پیگیری باید HTTPS باشد.")

    if parsed.hostname not in ALLOWED_POLL_HOSTS:
        raise BFLVideoError("میزبان آدرس پیگیری مجاز نیست.")

    if parsed.username or parsed.password:
        raise BFLVideoError("آدرس پیگیری نامعتبر است.")

    return url


async def _check_authorization(authorize):
    if authorize is None or not callable(authorize):
        raise BFLVideoAuthorizationError(
            "برای درخواست پولی، تأیید مدیر الزامی است."
        )

    result = authorize()

    if inspect.isawaitable(result):
        result = await result

    if result is not True:
        raise BFLVideoAuthorizationError(
            "قابلیت تولید ویدئو فعال نیست یا مجوز مصرف صادر نشده است."
        )


class BFLVideoClient:

    def __init__(self, client=None):
        self._client = client

    async def _get_client(self):
        if self._client is not None:
            return self._client, False

        timeout = httpx.Timeout(
            connect=20.0,
            read=90.0,
            write=60.0,
            pool=20.0,
        )

        client = httpx.AsyncClient(timeout=timeout)
        return client, True

    async def submit(
        self,
        prompt,
        authorize,
        aspect_ratio="16:9",
        duration=6,
        resolution="hd",
        mode="quality",
        start_frame=None,
        references=None,
        user=None,
    ):
        await _check_authorization(authorize)
        key = _api_key()
        if not key:
            raise BFLVideoError("کلید BFL_API_KEY در تنظیمات سرور موجود نیست.")

        prompt = str(prompt or "").strip()
        if not prompt:
            raise ValueError("توضیحات ویدئو نمی‌تواند خالی باشد.")
        if len(prompt) > 10000:
            raise ValueError("متن توضیحات ویدئو بیش از حد طولانی است.")

        allowed_ratios = {"auto", "21:9", "2:1", "16:9", "4:3", "1:1", "3:4", "9:16", "9:21"}
        if aspect_ratio not in allowed_ratios:
            raise ValueError("نسبت تصویر پشتیبانی نمی‌شود.")
        if not isinstance(duration, int) or not 5 <= duration <= 20:
            raise ValueError("مدت ویدئو باید بین ۵ تا ۲۰ ثانیه باشد.")
        if resolution not in {"hd", "fhd", "qhd", "uhd"}:
            raise ValueError("وضوح ویدئو پشتیبانی نمی‌شود.")
        if mode not in {"fast", "quality"}:
            raise ValueError("حالت تولید ویدئو پشتیبانی نمی‌شود.")
        if start_frame and references:
            raise ValueError("فریم شروع و فهرست منابع را هم‌زمان نمی‌توان ارسال کرد.")
        if references is not None:
            if not isinstance(references, list) or not 1 <= len(references) <= 8:
                raise ValueError("تعداد منابع ویدئو باید بین ۱ تا ۸ باشد.")
            for reference in references:
                if not isinstance(reference, dict) or reference.get("type") not in {"image", "video", "audio"}:
                    raise ValueError("نوع منبع ویدئو معتبر نیست.")
                url = reference.get("url", "")
                parsed = urlparse(url)
                if not (url.startswith("data:") or parsed.scheme in {"https", "http"}):
                    raise ValueError("آدرس منبع ویدئو معتبر نیست.")
        if start_frame:
            parsed = urlparse(start_frame)
            if not (start_frame.startswith("data:") or parsed.scheme in {"https", "http"}):
                raise ValueError("فریم شروع ویدئو معتبر نیست.")

        payload = {
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "duration": duration,
            "resolution": resolution,
            "mode": mode,
            "version": "latest",
        }
        if start_frame:
            payload["start_frame"] = start_frame
        if references:
            payload["references"] = references
        if user:
            payload["user"] = str(user)[:256]

        client, should_close = await self._get_client()
        try:
            response = await client.post(
                BFL_VIDEO_URL,
                headers={"x-key": key, "Content-Type": "application/json", "Accept": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            raise BFLVideoError(f"سرویس BFL درخواست را نپذیرفت. HTTP {exc.response.status_code}") from None
        except httpx.HTTPError as exc:
            raise BFLVideoError(f"ارتباط با سرویس BFL برقرار نشد: {type(exc).__name__}") from None
        except ValueError:
            raise BFLVideoError("پاسخ دریافتی از BFL معتبر نیست.") from None
        finally:
            if should_close:
                await client.aclose()

        polling_url = data.get("polling_url")
        request_id = data.get("id") or data.get("request_id")
        if not polling_url or not request_id:
            raise BFLVideoError("شناسه یا آدرس پیگیری در پاسخ BFL وجود ندارد.")
        _validate_poll_url(polling_url)
        return {
            "request_id": request_id,
            "polling_url": polling_url,
            "status": data.get("status", "Pending"),
            "model": "flux-3.1-video",
            "cost_credits": data.get("cost"),
        }

    async def poll(self, polling_url):
        polling_url = _validate_poll_url(polling_url)

        key = _api_key()
        if not key:
            raise BFLVideoError("کلید BFL_API_KEY موجود نیست.")

        client, should_close = await self._get_client()

        try:
            response = await client.get(
                polling_url,
                headers={
                    "x-key": key,
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

        except httpx.HTTPStatusError as exc:
            raise BFLVideoError(
                f"خطای پیگیری BFL: HTTP {exc.response.status_code}"
            ) from None

        except httpx.HTTPError as exc:
            raise BFLVideoError(
                f"خطای ارتباط هنگام پیگیری: {type(exc).__name__}"
            ) from None

        except ValueError:
            raise BFLVideoError("پاسخ پیگیری BFL معتبر نیست.") from None

        finally:
            if should_close:
                await client.aclose()

        status = str(data.get("status", "Unknown"))
        result = data.get("result") or {}

        if status.lower() == "ready":
            video_url = result.get("sample") or result.get("video_url")

            return {
                "status": "Ready",
                "video_url": video_url,
                "cost": data.get("cost"),
                "cost_credits": data.get("cost"),
                "request_id": data.get("id") or data.get("request_id"),
            }

        if status.lower() in {"error", "failed", "content_moderated", "content moderated", "request moderated", "no card generated"}:
            raise BFLVideoError(
                f"تولید ویدئو ناموفق بود. وضعیت: {status}"
            )

        return {
            "status": status,
            "video_url": None,
            "cost_credits": data.get("cost"),
            "request_id": data.get("id") or data.get("request_id"),
        }

    async def generate(
        self,
        prompt,
        authorize,
        aspect_ratio="16:9",
        duration=6,
        resolution="hd",
        mode="quality",
        start_frame=None,
        references=None,
        user=None,
        max_wait_seconds=300,
        poll_interval=5,
    ):
        submission = await self.submit(
            prompt=prompt,
            authorize=authorize,
            aspect_ratio=aspect_ratio,
            duration=duration,
            resolution=resolution,
            mode=mode,
            start_frame=start_frame,
            references=references,
            user=user,
        )

        deadline = time.monotonic() + max_wait_seconds
        while time.monotonic() < deadline:
            result = await self.poll(submission["polling_url"])
            if result["status"] == "Ready":
                if not result.get("video_url"):
                    raise BFLVideoError("وضعیت ویدئو آماده است اما لینک خروجی موجود نیست.")
                return {**submission, **result, "success": True}
            await asyncio.sleep(max(1, poll_interval))

        return {
            **submission,
            "status": "Processing",
            "success": False,
            "message": "تولید هنوز ادامه دارد؛ بعداً دوباره وضعیت را بررسی کنید.",
        }


bfl_video_client = BFLVideoClient()
