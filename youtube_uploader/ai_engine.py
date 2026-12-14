"""Engine gợi ý tiêu đề AI cho video.

Hỗ trợ các chế độ (cấu hình ở trang Thiết lập -> AI):
  - heuristic : không cần API key, sinh tiêu đề thông minh từ tên file/loại video
  - gemini    : dùng Gemini 3.5 Flash-Lite (miễn phí có giới hạn), cần API key
  - openai    : dùng OpenAI, cần OPENAI_API_KEY
Khi có key nhưng gọi lỗi, tự động fallback về heuristic.

Hỗ trợ đa ngôn ngữ: Tiếng Việt, Tiếng Anh, Tiếng Nhật, Tiếng Hàn, Tiếng Trung, v.v.
Hỗ trợ mẫu prompt do người dùng tạo và lưu (Prompt Builder).
"""
import base64
import json
import os
import random
import re
import urllib.request
import urllib.error

import config


# ---------------------------------------------------------------------------
# Các nhà cung cấp AI gợi ý tiêu đề
# ---------------------------------------------------------------------------
# "kind": "openai" dùng API tương thích OpenAI (POST /chat/completions).
# "kind": "gemini" dùng Google Generative Language API.
PROVIDERS = {
    "heuristic": {"label": "Heuristic (không cần key)", "kind": "heuristic"},
    "groq": {
        "label": "Groq — miễn phí, rất nhanh",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "label": "OpenRouter — nhiều model miễn phí",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
    },
    "deepseek": {
        "label": "DeepSeek — rẻ / gần miễn phí",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-chat",
    },
    "gemini": {
        "label": "Google Gemini — miễn phí, đọc khung hình",
        "kind": "gemini",
        "model": "gemini-3.5-flash-lite",
    },
    "openai": {
        "label": "OpenAI (GPT) — trả phí",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
    },
}


def _provider_meta(name: str) -> dict:
    return PROVIDERS.get(name, PROVIDERS["heuristic"])


# ---------------------------------------------------------------------------
# Hỗ trợ đa ngôn ngữ cho tiêu đề
# ---------------------------------------------------------------------------
LANGUAGES = {
    "vi": {"label": "Tiếng Việt", "code": "vi", "native": "Tiếng Việt"},
    "en": {"label": "Tiếng Anh", "code": "en", "native": "English"},
    "ja": {"label": "Tiếng Nhật", "code": "ja", "native": "日本語"},
    "ko": {"label": "Tiếng Hàn", "code": "ko", "native": "한국어"},
    "zh": {"label": "Tiếng Trung (Giản thể)", "code": "zh", "native": "中文"},
    "zh-TW": {"label": "Tiếng Trung (Phồn thể)", "code": "zh-TW", "native": "繁體中文"},
    "th": {"label": "Tiếng Thái", "code": "th", "native": "ไทย"},
    "id": {"label": "Tiếng Indonesia", "code": "id", "native": "Bahasa Indonesia"},
    "ms": {"label": "Tiếng Malaysia", "code": "ms", "native": "Bahasa Melayu"},
    "tl": {"label": "Tiếng Tagalog", "code": "tl", "native": "Tagalog"},
    "fr": {"label": "Tiếng Pháp", "code": "fr", "native": "Français"},
    "de": {"label": "Tiếng Đức", "code": "de", "native": "Deutsch"},
    "es": {"label": "Tiếng Tây Ban Nha", "code": "es", "native": "Español"},
    "pt": {"label": "Tiếng Bồ Đào Nha", "code": "pt", "native": "Português"},
    "ru": {"label": "Tiếng Nga", "code": "ru", "native": "Русский"},
    "ar": {"label": "Tiếng Ả Rập", "code": "ar", "native": "العربية"},
    "hi": {"label": "Tiếng Hindi", "code": "hi", "native": "हिन्दी"},
}


# ---------------------------------------------------------------------------
# Quản lý mẫu prompt do người dùng tạo (Prompt Builder)
# ---------------------------------------------------------------------------
def read_prompt_templates() -> dict:
    """Đọc danh sách mẫu prompt đã lưu."""
    try:
        with open(config.PROMPT_TEMPLATES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def write_prompt_templates(templates: dict) -> None:
    """Lưu danh sách mẫu prompt."""
    import os
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    with open(config.PROMPT_TEMPLATES_FILE, "w", encoding="utf-8") as f:
        json.dump(templates, f, ensure_ascii=False, indent=2)


def save_prompt_template(name: str, prompt: str, language: str = "vi",
                         description: str = "") -> None:
    """Lưu một mẫu prompt mới hoặc cập nhật mẫu đã có."""
    templates = read_prompt_templates()
    templates[name] = {
        "prompt": prompt,
        "language": language,
        "description": description,
        "created_at": __import__("datetime").datetime.now().isoformat(),
    }
    write_prompt_templates(templates)


def delete_prompt_template(name: str) -> bool:
    """Xóa một mẫu prompt. Trả về True nếu xóa thành công."""
    templates = read_prompt_templates()
    if name in templates:
        del templates[name]
        write_prompt_templates(templates)
        return True
    return False


def get_prompt_template(name: str) -> dict | None:
    """Lấy chi tiết một mẫu prompt theo tên."""
    templates = read_prompt_templates()
    return templates.get(name)


# ---------------------------------------------------------------------------
# Cấu hình AI (đọc/ghi config/ai.json)
# ---------------------------------------------------------------------------
# Prompt mặc định. Hỗ trợ các biến: {subject}, {kind}, {duration}, {aspect},
# {tags}, {description}, {language}. Kết quả LUÔN được cắt còn tối đa 100 ký tự.
DEFAULT_PROMPT = (
    "Viết MỘT tiêu đề {language} THẬT HẤP DẪN, gây tò mò, dùng hook mạnh, "
    "kèm 2-3 hashtag ở cuối, TỐI ĐA 100 ký tự. Nếu có khung hình, ưu tiên "
    "nội dung thực tế trong video; tên file chỉ để tham khảo.\n"
    "Chủ đề: {subject}\nĐịnh dạng: {kind}\nThời lượng: {duration}s, tỉ lệ {aspect}\n"
    "Tags: {tags}\nMô tả: {description}"
)

# Prompt theo ngôn ngữ (dùng khi không có prompt tùy chỉnh)
LANGUAGE_PROMPTS = {
    "vi": "Viết MỘT tiêu đề tiếng Việt THẬT HẤP DẪN, gây tò mò, dùng hook mạnh, kèm 2-3 hashtag ở cuối, TỐI ĐA 100 ký tự.",
    "en": "Write ONE catchy English title that sparks curiosity, uses strong hooks, includes 2-3 hashtags at the end, MAX 100 characters.",
    "ja": "日本語で魅力的なタイトルを1つ書いてください。好奇心を刺激し、強いフックを使い、最後に2-3個のハッシュタグをつけ、最大100文字以内。",
    "ko": "한국어로 매력적인 제목 1개를 작성하세요. 호기심을 자극하고 강력한 훅을 사용하며, 끝에 2-3개 해시태그 포함, 최대 100자.",
    "zh": "写一个中文吸引人的标题，激发好奇心，使用强钩子，结尾加2-3个标签，最多100字。",
    "zh-TW": "寫一個中文吸引人的標題，激發好奇心，使用強鉤子，結尾加2-3個標籤，最多100字。",
    "th": "เขียนหัวข้อภาษาไทยที่ดึงดูดใจ สร้างความอยากรู้ ใช้ hook แข็งแกรง พร้อมแฮชแท็ก 2-3 ตัวท้ายสุด ไม่เกิน 100 ตัวอักษร",
    "id": "Tulis SATU judul Bahasa Indonesia yang menarik, memicu rasa ingin tahu, gunakan hook kuat, sertakan 2-3 hashtag di akhir, MAKS 100 karakter.",
    "ms": "Tulis SATU tajuk Bahasa Melayu yang menarik, mencetuskan rasa ingin tahu, gunakan hook kuat, sertakan 2-3 hashtag di hujung, MAKS 100 aksara.",
    "tl": "Sulat ang ISA na nakakakitang pamagat sa Tagalog, pukawin ang kawili-wili, gamit ang malakas na hook, ilagay ang 2-3 hashtag sa dulo, MAX 100 character.",
    "fr": "Écrivez UN titre en français TRÈS ACCROCHEUR, qui suscite la curiosité, avec des hooks forts, 2-3 hashtags à la fin, MAX 100 caractères.",
    "de": "Schreiben Sie EINEN fesselnden deutschen Titel, der Neugier weckt, starke Hooks nutzt, 2-3 Hashtags am Ende, MAX 100 Zeichen.",
    "es": "Escriba UN título en español MUY ATRACTIVO, que despierte curiosidad, use hooks fuertes, 2-3 hashtags al final, MÁX 100 caracteres.",
    "pt": "Escreva UM título em português MUITO ATRAENTE, que desperte curiosidade, use hooks fortes, 2-3 hashtags no final, MÁX 100 caracteres.",
    "ru": "Напишите ОДИН привлекательный заголовок на русском, вызывающий любопытство, с сильными хуками, 2-3 хэштега в конце, МАКС 100 символов.",
    "ar": "اكتب عنواناً واحداً باللغة العربية جذاباً جداً، يثير الفضول، يستخدم خطافات قوية، مع 2-3 هاشتاق في النهاية، بحد أقصى 100 حرف.",
    "hi": "हिंदी में एक आकर्षक शीर्षक लिखें जो जिज्ञासा जगाए, मजबूत हुक का उपयोग करे, अंत में 2-3 हैशटैग हों, अधिकतम 100 अक्षर।",
}


def _get_language_prompt(lang_code: str) -> str:
    """Lấy prompt mặc định cho ngôn ngữ, fallback về tiếng Việt."""
    return LANGUAGE_PROMPTS.get(lang_code, LANGUAGE_PROMPTS["vi"])


# Prompt chuyên kênh sức khỏe / tâm lý học (do người dùng cung cấp)
SUC_KHOE_PROMPT = (
    "<role>\n"
    "Bạn là chuyên gia tối ưu tiêu đề video ngắn (YouTube Shorts, TikTok, Reels) "
    "theo hướng tâm lý học chiều sâu, sắc sảo và cuốn hút.\n"
    "</role>\n\n"
    "<input_data>\n"
    "- Chủ đề gốc: {subject}\n"
    "- Mô tả: {description}\n"
    "- Từ khóa: {tags}\n"
    "</input_data>\n\n"
    "<instructions>\n"
    "Từ dữ liệu đầu vào, hãy lọc bỏ hoàn toàn số lượt xem, lượt tương tác và dãy số ID "
    "thừa ở đầu/cuối. Viết lại thành 1 tiêu đề duy nhất chuẩn tâm lý học theo quy tắc:\n"
    "1. Văn phong: Sắc sảo, tỉnh táo, kết hợp yếu tố \"cảnh tỉnh\" (nhận diện bẫy tâm lý, "
    "hành vi thao túng, điểm mù) và \"chữa lành/nâng cấp\" (thấu hiểu bản thân, làm chủ "
    "cảm xúc). Không giật tít rẻ tiền.\n"
    "2. Độ dài: Dòng tiêu đề chính BẮT BUỘC dưới 100 ký tự, nằm gọn trên 1 dòng.\n"
    "3. Tuyệt đối KHÔNG chào hỏi, KHÔNG giải thích, KHÔNG viết thêm bất kỳ từ nào ngoài "
    "định dạng đầu ra bên dưới.\n"
    "</instructions>\n\n"
    "<output_format>\n"
    "Bản chất tâm lý: [Nội dung tiêu đề tối ưu dưới 100 ký tự] 🧠\n\n"
    "#xuhuong #shorts #fyp\n"
    "</output_format>"
)

# Các mẫu prompt nhanh (chọn ở trang Thiết lập)
PROMPT_PRESETS = {
    "mac_dinh": {"label": "Mặc định (hấp dẫn chung)", "prompt": DEFAULT_PROMPT},
    "suc_khoe": {"label": "Kênh sức khỏe (tâm lý học)", "prompt": SUC_KHOE_PROMPT},
}


def read_ai_config() -> dict:
    try:
        with open(config.AI_CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"provider": "heuristic", "api_key": "", "prompt": ""}


def write_ai_config(provider: str, api_key: str, prompt: str = None, language: str = None) -> None:
    import os
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    data = {"provider": provider, "api_key": api_key}
    if prompt is not None:
        data["prompt"] = prompt
    if language is not None:
        data["language"] = language
    with open(config.AI_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def ai_config_status() -> dict:
    cfg = read_ai_config()
    name = cfg.get("provider", "heuristic")
    meta = _provider_meta(name)
    return {
        "provider": name,
        "provider_label": meta.get("label", name),
        "has_key": bool(cfg.get("api_key", "")),
        "kind": meta.get("kind"),
        "prompt": cfg.get("prompt", ""),
        "language": cfg.get("language", "vi"),
    }


_METRIC_RE = re.compile(
    r"((?<![A-Za-z0-9])_*\d+(?:[.,]\d+)?[KkMmBb]?(?:[\s_]+)?"
    r"(?:views?|lượt[\s_]*xem|reactions?|lượt[\s_]*tương[\s_]*tác|"
    r"comments?|bình[\s_]*luận|likes?|shares?|chia[\s_]*sẻ|"
    r"followers?|người[\s_]*theo[\s_]*dõi)(?![A-Za-z])_*"
    r"|(?<![A-Za-z0-9])_*\d+(?:[.,]\d+)?[KkMmBb](?![A-Za-z0-9])_*"
    r"|(?<![A-Za-z0-9])_*\d{4,}(?![A-Za-z0-9])_*)"
)


def _strip_metrics(text: str, remove_hashtags: bool = True) -> str:
    """Loại bỏ số lượt xem, lượt tương tác, dãy số ID thừa khỏi chuỗi."""
    if not text:
        return text
    text = _METRIC_RE.sub(" ", text)
    # Dọn dấu phân tách, dấu phẩy, hashtag thừa
    text = re.sub(r"\s*[|｜·•]\s*", " ", text)
    text = re.sub(r"\s*,\s*", ", ", text)
    text = re.sub(r"(?:,\s*)+", ", ", text)
    if remove_hashtags:
        text = re.sub(r"#+\s*", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" ,|｜·•-–—#\t")


def clean_title(text: str, limit: int = 100) -> str:
    """Lọc số liệu tương tác và chuẩn hóa tiêu đề theo giới hạn ký tự."""
    text = " ".join(_strip_metrics(str(text), remove_hashtags=False).split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,|-—–:.!")


def _fill_prompt(template: str, probe: dict, filename: str, tags, description: str,
                 language: str = "vi") -> str:
    """Thay các biến trong prompt bằng dữ liệu thực của video.

    Luôn lọc bỏ số lượt xem / tương tác / ID thừa trước khi đưa vào prompt.
    """
    kind = "Short" if probe.get("kind") == "short" else "Long"
    lang_label = LANGUAGES.get(language, LANGUAGES["vi"])["label"]
    clean_tags = ", ".join(_strip_metrics(t) for t in (tags or []) if _strip_metrics(t))
    clean_desc = _strip_metrics(description or "")
    return (template
            .replace("{subject}", _strip_metrics(_clean_words(filename)))
            .replace("{kind}", kind)
            .replace("{duration}", str(int(probe.get("duration", 0) or 0)))
            .replace("{aspect}", str(probe.get("aspect", "?")))
            .replace("{tags}", clean_tags)
            .replace("{description}", clean_desc[:200])
            .replace("{language}", lang_label))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def suggest_titles(video_probe: dict, filename: str, tags=None,
                   description: str = "", video_frames=None, trends=None) -> list:
    """Trả về danh sách tiêu đề gợi ý cho video."""
    titles, _ = suggest_titles_with_status(
        video_probe, filename, tags, description, video_frames, trends
    )
    return titles


def suggest_titles_with_status(video_probe: dict, filename: str, tags=None,
                               description: str = "", video_frames=None,
                               trends=None) -> tuple:
    """Gợi ý tiêu đề và cho biết AI bên ngoài có tạo được kết quả hay không."""
    kind = video_probe.get("kind", "long")
    cfg = read_ai_config()
    provider = cfg.get("provider", "heuristic")
    api_key = cfg.get("api_key", "")
    meta = _provider_meta(provider)

    if meta["kind"] != "heuristic" and api_key:
        try:
            titles = _call_api_provider(provider, api_key, video_probe,
                                        filename, tags, description,
                                        video_frames, trends)
            if titles:
                return [clean_title(title) for title in titles[:5]], True
        except Exception as exc:  # noqa: BLE001
            print(f"[AI] {provider} lỗi, fallback heuristic: {exc}")

    return _heuristic(filename, kind, video_probe, tags, description), False


def generate_title(video_probe: dict, filename: str, tags=None,
                   description: str = "", video_frames=None,
                   trends=None) -> str:
    """Sinh MỘT tiêu đề hấp dẫn (có hashtag) tối đa 100 ký tự.

    Dùng cho batch upload: mỗi video được gợi ý 1 tiêu đề nhanh.
    """
    title, _ = generate_title_with_status(
        video_probe, filename, tags, description, video_frames, trends
    )
    return title


def generate_title_with_status(video_probe: dict, filename: str, tags=None,
                               description: str = "", video_frames=None,
                               trends=None) -> tuple:
    """Sinh tiêu đề và cho biết AI bên ngoài có tạo được kết quả hay không."""
    kind = video_probe.get("kind", "long")
    cfg = read_ai_config()
    provider = cfg.get("provider", "heuristic")
    api_key = cfg.get("api_key", "")
    meta = _provider_meta(provider)

    if meta["kind"] != "heuristic" and api_key:
        try:
            title = _call_api_single(provider, api_key, video_probe,
                                     filename, tags, description,
                                     video_frames, trends)
            if title:
                return clean_title(title), True
        except Exception as exc:  # noqa: BLE001
            print(f"[AI] {provider} lỗi, fallback heuristic: {exc}")

    return _heuristic_single(filename, kind, video_probe, tags, description), False


# ---------------------------------------------------------------------------
# Heuristic (không cần key)
# ---------------------------------------------------------------------------
_HOOKS_SHORT = [
    "Xem đến cuối", "Bạn sẽ bất ngờ", "Viral", "Đừng bỏ lỡ",
    "Siêu nhanh", "Mẹo cực hay", "Ít ai biết", "Thử ngay",
]
_HOOKS_LONG = [
    "Hướng dẫn đầy đủ", "Chi tiết từ A-Z", "Bí quyết",
    "Kinh nghiệm thực tế", "Tổng hợp", "Chuyên sâu",
    "Góc nhìn mới", "Hành trình",
]


def _clean_words(filename: str) -> str:
    """Tách từ khóa từ tên file: bỏ đuôi, dấu gạch, viết hoa từng từ."""
    name = os.path.splitext(_strip_metrics(filename))[0]
    # Thay dấu phân tách bằng khoảng trắng
    name = re.sub(r"[-_.]+", " ", name)
    name = re.sub(r"\b\d{4,}\b", "", name)  # bỏ năm như 2024
    words = [w for w in name.split() if len(w) > 1]
    if not words:
        words = ["video"]
    # Viết hoa
    return " ".join(w[:1].upper() + w[1:] for w in words)


def _heuristic(filename, kind, probe, tags, description) -> list:
    subject = _clean_words(filename)
    titles = []
    labels = ["", " | #Shorts" if kind == "short" else ""]

    if kind == "short":
        templates = [
            f"{subject}",
        ]
        templates += [f"{subject} — {hook}" for hook in _HOOKS_SHORT]
    else:
        templates = [
            f"{subject} | {hook}" for hook in _HOOKS_LONG
        ]

    for i, t in enumerate(templates[:6]):
        titles.append(t.strip() + labels[i % len(labels)])

    return [clean_title(t) for t in titles if t.strip()][:5]


_SHORT_HASHTAGS = "#Shorts #fyp #xuhuong"
_LONG_HASHTAGS = "#hướng_dẫn #mẹo_hay"


def _heuristic_single(filename, kind, probe, tags, description) -> str:
    """Sinh 1 tiêu đề hấp dẫn (có hashtag) ≤ 100 ký tự, không cần key."""
    subject = _clean_words(filename)

    # Lấy thêm từ khóa từ tags để tiêu đề "chạm" hơn
    extra = ""
    if tags:
        extra_words = [_strip_metrics(t) for t in tags]
        extra_words = [t for t in extra_words if 2 <= len(t) <= 15]
        extra = " ".join(extra_words[:2]).strip()
    if extra:
        subject = f"{subject} {extra}"

    if kind == "short":
        hook = random.choice(["Đừng bỏ lỡ", "Xem đến cuối", "Bạn sẽ bất ngờ",
                              "Viral", "Mẹo cực hay", "Ít ai biết"])
        base = f"{subject} — {hook} {_SHORT_HASHTAGS}"
    else:
        hook = random.choice(["Hướng dẫn đầy đủ", "Bí quyết", "Chi tiết A-Z",
                              "Góc nhìn mới", "Kinh nghiệm thực tế"])
        base = f"{subject} | {hook} {_LONG_HASHTAGS}"

    return clean_title(base)
# ---------------------------------------------------------------------------
# Providers qua REST (không cần thêm thư viện)
# ---------------------------------------------------------------------------
def _call_api_provider(provider, api_key, probe, filename, tags, description,
                       video_frames=None, trends=None) -> list:
    kind = probe.get("kind", "long")
    duration = probe.get("duration", 0)
    aspect = probe.get("aspect", "?")
    subject = _clean_words(filename)

    cfg = read_ai_config()
    language = cfg.get("language", "vi")
    lang_label = LANGUAGES.get(language, LANGUAGES["vi"])["label"]

    system = (
        "Bạn là chuyên gia viết tiêu đề YouTube hấp dẫn. "
        f"{_video_grounding_instruction(video_frames)} "
        "Luôn trả về ĐÚNG định dạng JSON: {\"titles\": [\"...\", \"...\", ...]}. "
        "Chỉ trả về JSON, không thêm gì khác."
    )
    short_note = "Thêm '#Shorts' vào vài tiêu đề." if kind == "short" else ""
    clean_tags = ", ".join(_strip_metrics(tag) for tag in (tags or []))
    clean_description = _strip_metrics(description or "")
    user = (
        f"Viết 5 tiêu đề {lang_label} THẬT HẤP DẪN, gây tò mò, hook mạnh, "
        f"mỗi tiêu đề TỐI ĐA 100 ký tự và kèm 2-3 hashtag ở cuối.\n"
        f"Chủ đề: {subject}\nĐịnh dạng: {'Short dọc' if kind == 'short' else 'Long ngang'}\n"
        f"Thời lượng: {duration:.0f}s, tỉ lệ {aspect}\n"
        f"Tags: {clean_tags}\nMô tả: {clean_description[:150]}\n{short_note}"
    )
    user = _add_trend_context(user, trends)
    return _call_provider_text(provider, api_key, system, user, video_frames)


def _call_api_single(provider, api_key, probe, filename, tags, description,
                     video_frames=None, trends=None) -> str:
    """Gọi provider để lấy MỘT tiêu đề duy nhất (có hashtag, ≤100 ký tự)."""
    system = (
        "Bạn là chuyên gia viết tiêu đề YouTube hấp dẫn. "
        f"{_video_grounding_instruction(video_frames)} "
        "Luôn trả về ĐÚNG định dạng JSON: {\"titles\": [\"<tiêu đề>\"]}. "
        "Chỉ 1 tiêu đề, không thêm gì khác."
    )
    # Dùng prompt tùy chỉnh nếu người dùng đã đặt ở trang Thiết lập
    cfg = read_ai_config()
    prompt = (cfg.get("prompt") or "").strip() or DEFAULT_PROMPT
    language = cfg.get("language", "vi")
    user = _fill_prompt(prompt, probe, filename, tags, description, language)
    user = _add_trend_context(user, trends)
    titles = _call_provider_text(provider, api_key, system, user, video_frames)
    return titles[0] if titles else ""


def _video_grounding_instruction(video_frames) -> str:
    if video_frames:
        return (
            "Ưu tiên nội dung nhìn thấy trong khung hình và thông tin video; "
            "không bịa chi tiết hoặc giật tít sai sự thật."
        )
    return (
        "Chỉ dựa trên thông tin văn bản được cung cấp; không bịa nội dung "
        "hình ảnh hoặc chi tiết không có căn cứ."
    )


def _add_trend_context(user: str, trends) -> str:
    if not trends:
        return user
    trend_lines = "\n".join(f"- {title}" for title in trends[:20])
    return (
        f"{user}\n\nXu hướng YouTube phổ biến gần đây tại Việt Nam "
        f"(chỉ dùng làm ngữ cảnh, không sao chép):\n{trend_lines}\n"
        "Chỉ tận dụng cách đặt hook hoặc chủ đề xu hướng nếu thực sự liên quan "
        "đến video. Không gán nội dung xu hướng không có trong video."
    )


def _call_provider_text(provider, api_key, system, user,
                        video_frames=None) -> list:
    meta = _provider_meta(provider)
    kind = meta.get("kind")
    if kind == "gemini":
        return _gemini(meta, api_key, system, user, video_frames)
    if kind == "openai":
        return _openai_compatible(meta, api_key, system, user)
    return []


def _gemini(meta, api_key, system, user, video_frames=None) -> list:
    model = meta.get("model", "gemini-3.5-flash-lite")
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?key=" + api_key)
    parts = [{"text": user}]
    for frame in video_frames or []:
        parts.append({
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(frame).decode("ascii"),
            }
        })
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
    }
    data = _post_json(url, payload)
    items = data.get("candidates", [])
    if not items:
        return []
    text = items[0].get("content", {}).get("parts", [{}])[0].get("text", "")
    return _parse_titles(text)


def _openai_compatible(meta, api_key, system, user) -> list:
    """Gọi các API tương thích OpenAI: Groq, OpenRouter, DeepSeek, OpenAI."""
    url = meta["base_url"]
    payload = {
        "model": meta.get("model", "gpt-4o-mini"),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.9,
    }
    headers = {"Authorization": f"Bearer {api_key}"}
    data = _post_json(url, payload, headers)
    text = data.get("choices", [{}])[0].get("message", {}).get("content", "")
    return _parse_titles(text)


def _post_json(url, payload, headers=None) -> dict:
    headers = headers or {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_titles(text: str) -> list:
    """Trích 5 tiêu đề từ chuỗi JSON/txt mà model trả về."""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            titles = data.get("titles", [])
            if isinstance(titles, list):
                return [t.strip() for t in titles if t.strip()]
        except json.JSONDecodeError:
            pass
    # Fallback: tách theo dòng có số thứ tự hoặc dấu *
    lines = [re.sub(r"^[\d*.\-\[\]\s]+", "", ln).strip()
             for ln in text.splitlines()]
    return [ln for ln in lines if ln][:5]