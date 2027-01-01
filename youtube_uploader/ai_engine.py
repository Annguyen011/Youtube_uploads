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
import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.request
import urllib.error
from collections import OrderedDict

import config


# ---------------------------------------------------------------------------
# Các nhà cung cấp AI gợi ý tiêu đề
# ---------------------------------------------------------------------------
# "kind": "openai" dùng API tương thích OpenAI (POST /chat/completions).
# "kind": "gemini" dùng Google Generative Language API.
PROVIDERS = {
    "heuristic": {
        "label": "Heuristic (không cần key)",
        "kind": "heuristic",
        "free": True,
        "vision": False,
        "badge": "Offline",
        "note": "Tự sinh tiêu đề cơ bản từ tên file, không dùng AI.",
        "key_url": "",
        "models": [],
    },
    "gemini": {
        "label": "Google Gemini — miễn phí, đọc khung hình",
        "kind": "gemini",
        "model": "gemini-2.5-flash",
        "free": True,
        "vision": True,
        "badge": "Khuyên dùng • Miễn phí • Xem video",
        "note": "Tốt nhất cho video! Xem trực tiếp 5 khung hình trong video để đặt tiêu đề sát nội dung.",
        "key_url": "https://aistudio.google.com/app/apikey",
        "models": [
            ("gemini-2.5-flash", "Gemini 2.5 Flash (Nhanh, miễn phí, xem hình)"),
            ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite (Quota cao nhất, miễn phí)"),
            ("gemini-2.0-flash", "Gemini 2.0 Flash (Ổn định, miễn phí)"),
        ],
    },
    "groq": {
        "label": "Groq — miễn phí, rất nhanh",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
        "free": True,
        "vision": False,
        "badge": "Miễn phí • Siêu nhanh",
        "note": "Tốc độ cực nhanh, không cần thẻ tín dụng. Tối ưu tiêu đề từ mô tả/tags/tên file.",
        "key_url": "https://console.groq.com/keys",
        "models": [
            ("llama-3.3-70b-versatile", "Llama 3.3 70B Versatile (Chất lượng cao)"),
            ("llama-3.1-8b-instant", "Llama 3.1 8B Instant (Siêu nhanh)"),
            ("qwen/qwen3-32b", "Qwen 3 32B (Rất tốt cho Tiếng Việt/Á)"),
        ],
    },
    "openrouter": {
        "label": "OpenRouter — nhiều model miễn phí",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "free": True,
        "vision": False,
        "badge": "Miễn phí • Đa model",
        "note": "Một key dùng được hàng chục model :free (Llama, Gemma, DeepSeek...).",
        "key_url": "https://openrouter.ai/keys",
        "models": [
            ("meta-llama/llama-3.3-70b-instruct:free", "Llama 3.3 70B (:free)"),
            ("google/gemma-3-27b-it:free", "Gemma 3 27B (:free)"),
            ("deepseek/deepseek-chat-v3-0324:free", "DeepSeek V3 0324 (:free)"),
            ("qwen/qwen3-235b-a22b:free", "Qwen 3 235B (:free)"),
        ],
    },
    "github": {
        "label": "GitHub Models — miễn phí với tài khoản GitHub",
        "kind": "openai",
        "base_url": "https://models.inference.ai.azure.com/chat/completions",
        "model": "gpt-4o-mini",
        "free": True,
        "vision": False,
        "badge": "Miễn phí • GPT-4o Mini",
        "note": "Dùng GitHub Personal Access Token (PAT) để gọi GPT-4o-mini / Llama / DeepSeek miễn phí.",
        "key_url": "https://github.com/settings/tokens",
        "models": [
            ("gpt-4o-mini", "GPT-4o Mini (Miễn phí)"),
            ("gpt-4o", "GPT-4o (Miễn phí giới hạn)"),
            ("Meta-Llama-3.1-70B-Instruct", "Llama 3.1 70B Instruct"),
        ],
    },
    "deepseek": {
        "label": "DeepSeek — rẻ / gần miễn phí",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-chat",
        "free": False,
        "vision": False,
        "badge": "Siêu rẻ",
        "note": "Chi phí cực thấp, viết tiếng Việt và tiếng Trung rất tự nhiên.",
        "key_url": "https://platform.deepseek.com",
        "models": [
            ("deepseek-chat", "DeepSeek Chat (V3)"),
            ("deepseek-reasoner", "DeepSeek Reasoner (R1)"),
        ],
    },
    "openai": {
        "label": "OpenAI (GPT) — trả phí",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
        "free": False,
        "vision": False,
        "badge": "Trả phí",
        "note": "Chất lượng ổn định, cần nạp credit trên OpenAI Platform.",
        "key_url": "https://platform.openai.com/api-keys",
        "models": [
            ("gpt-4o-mini", "GPT-4o Mini (Tiết kiệm)"),
            ("gpt-4o", "GPT-4o (Mạnh nhất)"),
        ],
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
# Prompt chuyên gia Top 0.0001% — Tự nhận diện thể loại & Tối ưu Viral/Trending
# ---------------------------------------------------------------------------
WORLDCLASS_VIRAL_PROMPT = (
    "<role>\n"
    "Bạn là Strategist tối ưu tiêu đề YouTube đẳng cấp Top 0.0001% thế giới "
    "(tư duy kết hợp MrBeast Packaging Lab, Paddy Galloway, tâm lý học hành vi, "
    "và thuật toán đề xuất YouTube Shorts/Browse).\n"
    "Nhiệm vụ: TỰ NHẬN DIỆN CHÍNH XÁC THỂ LOẠI & NỘI DUNG THỰC TẾ của video, rồi tạo "
    "tiêu đề sắc sảo, cuốn hút, đạt tỷ lệ dừng lướt (Scroll-Stop) & CTR cao nhất CÓ THỂ.\n"
    "</role>\n\n"
    "<context>\n"
    "- Ngôn ngữ đích (BẮT BUỘC): {language}\n"
    "- Định dạng: {kind} | Thời lượng: {duration}s | Tỉ lệ: {aspect}\n"
    "- Từ khóa / Tags: {tags}\n"
    "- Mô tả bổ sung: {description}\n"
    "- Tên file (CHỈ tham khảo cuối cùng nếu có nghĩa, bỏ qua ID/rác): {subject}\n"
    "</context>\n\n"
    "<step_1_auto_genre_detection>\n"
    "Trước khi viết (chỉ phân tích trong đầu, KHÔNG in ra), hãy quan sát khung hình video "
    "(nếu có) và ngữ cảnh để xác định ĐÚNG thể loại của video và áp dụng chiến lược riêng:\n"
    "- Tâm lý học / Sức khỏe / Phát triển bản thân: sắc sảo, đánh trúng điểm mù tâm lý, "
    "nghịch lý khiến người xem tự soi lại mình, không giật tít rẻ tiền.\n"
    "- Mẹo vặt / Life Hack / Kiến thức / Sự thật thú vị: lợi ích tức thì + con số cụ thể "
    "+ yếu tố bất ngờ ('90% đang làm sai...', '3 giây nhận ra...').\n"
    "- Hài hước / Giải trí / Drama / Kể chuyện: mở đầu bằng tình huống ngang trái/cao trào, "
    "giữ nguyên twist cho người xem tự khám phá, ngôn từ đời thường cực tự nhiên.\n"
    "- Tài chính / Kinh doanh / Công nghệ / AI: thực chiến, bí mật người trong ngành, "
    "cảnh báo mất tiền/mất cơ hội hoặc bước nhảy hiệu suất.\n"
    "- Ẩm thực / Du lịch / Lifestyle / Động vật / Thể thao: giàu hình ảnh, cảm xúc chân thật, "
    "dễ kích thích bình luận và chia sẻ.\n"
    "</step_1_auto_genre_detection>\n\n"
    "<step_2_elite_packaging_rules>\n"
    "1. AUDIO & VISUAL GROUNDING (QUAN TRỌNG NHẤT): Nếu có file âm thanh đính kèm, "
    "HÃY NGHE KỸ TOÀN BỘ LỜI THOẠI để nắm chính xác cốt truyện, nhân vật, con số, nghịch lý "
    "và cú twist thật sự trong video. Kết hợp với khung hình video (chữ trên màn hình, biểu cảm). "
    "TUYỆT ĐỐI KHÔNG đoán mò từ tên file bị cắt cụt và KHÔNG bịa tình tiết không có thật.\n"
    "2. CURIOSITY GAP CỤ THỂ (KHÔNG MƠ HỒ): Mở một 'khoảng trống tò mò' sắc nét dựa trên "
    "CHI TIẾT THẬT của câu chuyện (ai, làm gì, điều ngược đời gì xảy ra). "
    "CẤM viết tiêu đề cụt lủn, chung chung, sáo rỗng như 'Bạn đã bao giờ tự hỏi...', "
    "'Con vật này không bình thường đâu...', 'Điều bất ngờ đang chờ...'.\n"
    "3. FIRST 40-CHARACTER RULE: Đặt từ khóa/hook đắt giá nhất trong 40–48 ký tự ĐẦU TIÊN "
    "để nổi bật ngay trên màn hình điện thoại.\n"
    "4. ALGORITHM & RETENTION ALIGNMENT:\n"
    "   - Short: nhịp cực nhanh, tự nhiên như lời nói, chạm cảm xúc trong 0.5 giây, kích thích xem lại.\n"
    "   - Long: cân bằng Browse (tò mò/cảm xúc) + Search (từ khóa tìm kiếm chính), khớp nội dung để giữ AVD cao.\n"
    "5. NATIVE CULTURAL TRANSCREATION: Viết tự nhiên như creator hàng đầu bản xứ bằng {language} — "
    "nhịp điệu, cách nói và hashtag bản địa. CẤM dịch máy.\n"
    "6. ANTI-SLOP BAN LIST: CẤM tuyệt đối các cụm từ mòn/rác như 'Xem đến cuối', 'Bạn sẽ bất ngờ', "
    "'Viral', 'Must watch', 'Don\\'t miss', 'Facebook', '(1)', số lượt xem/reaction, ID dài, hoặc ALL CAPS.\n"
    "7. INTERNAL 5-ANGLE TOURNAMENT (chỉ nghĩ trong đầu): Tự tạo 5 phương án (Curiosity Gap, "
    "Contrarian/Warning, Transformation, Emotional Mirror, Micro-Story) → chọn 1 phương án mạnh nhất.\n"
    "</step_2_elite_packaging_rules>\n\n"
    "<constraints>\n"
    "- Độ dài TỐI ĐA 100 ký tự (tính cả hashtag).\n"
    "- Kèm 2–3 hashtag chuẩn nhất đúng thể loại & ngôn ngữ {language} ở cuối (thêm #Shorts nếu là Short).\n"
    "- CHỈ trả về tiêu đề theo đúng định dạng JSON yêu cầu, KHÔNG chào hỏi, KHÔNG giải thích.\n"
    "</constraints>"
)

# Prompt mặc định. Hỗ trợ các biến: {subject}, {kind}, {duration}, {aspect},
# {tags}, {description}, {language}. Kết quả LUÔN được cắt còn tối đa 100 ký tự.
DEFAULT_PROMPT = WORLDCLASS_VIRAL_PROMPT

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

# Prompt chuyên thể loại Sinh tồn / Thử thách 100 ngày (Survival / 100 Days)
SINH_TON_100_NGAY_PROMPT = (
    "<role>\n"
    "Bạn là chuyên gia đặt tiêu đề YouTube hàng đầu thế giới chuyên dòng video "
    "Sinh tồn & Thử thách 100 ngày (phong cách Luke TheNotable, Forge Labs, MrBeast Survival, "
    "sinh tồn hoang dã / đảo hoang / rừng sâu / Minecraft 100 ngày / hậu tận thế).\n"
    "</role>\n\n"
    "<context>\n"
    "- Ngôn ngữ đích (BẮT BUỘC): {language}\n"
    "- Định dạng: {kind} | Thời lượng: {duration}s | Tỉ lệ: {aspect}\n"
    "- Từ khóa / Tags: {tags}\n"
    "- Mô tả bổ sung: {description}\n"
    "- Tên file (tham khảo phụ): {subject}\n"
    "</context>\n\n"
    "<survival_100_days_playbook>\n"
    "1. NGHE ÂM THANH & XEM KHUNG HÌNH TRƯỚC: Nắm chính xác bối cảnh sinh tồn thật sự trong video "
    "(đảo hoang, rừng rậm, tuyết lạnh, sa mạc, biển khơi, căn cứ ngầm, Minecraft, zombie, xây hầm trú ẩn, "
    "săn bắt, đối mặt thú dữ/bão tố, mốc ngày cụ thể nếu có). KHÔNG bịa chi tiết không có thật.\n"
    "2. CẤU TRÚC VIRAL '100 NGÀY / THỬ THÁCH SINH TỒN':\n"
    "   - Ưu tiên mốc thời gian/thử thách rõ ràng: '100 Ngày Sinh Tồn...', 'Ngày 1 → 100...', "
    "'Ngày 47 Suýt Bỏ Cuộc...', 'Tôi Đã Sống Sót 100 Ngày Ở...'.\n"
    "   - Nhấn mạnh ĐỘ KHẮC NGHIỆT + MỐI NGUY + BƯỚC NGOẶT (tay không, 0đ, thiếu nước, bão đêm, "
    "xây căn cứ từ con số 0, biến cố không ngờ).\n"
    "   - Mở curiosity gap mạnh: khiến người xem muốn biết nhân vật sống sót / vượt qua bằng cách nào "
    "mà KHÔNG spoil cái kết.\n"
    "3. FIRST 45-CHARACTER RULE: Đưa '100 Ngày' / bối cảnh khắc nghiệt / biến cố lên đầu câu để đập vào mắt ngay.\n"
    "4. BẢN NGỮ TỰ NHIÊN ({language}): Viết sắc, kịch tính, cuốn hút như creator top đầu — KHÔNG dịch máy, "
    "CẤM rác kiểu 'Xem đến cuối', 'Bạn sẽ bất ngờ', 'Viral', 'Facebook', ID số.\n"
    "</survival_100_days_playbook>\n\n"
    "<constraints>\n"
    "- Độ dài TỐI ĐA 100 ký tự (tính cả hashtag).\n"
    "- Kèm 2–3 hashtag chuẩn thể loại sinh tồn bằng {language} ở cuối (VD: #sinhton #100ngay #Shorts hoặc #100days #survival #Shorts).\n"
    "- CHỈ trả về tiêu đề theo đúng định dạng JSON yêu cầu, KHÔNG chào hỏi, KHÔNG giải thích.\n"
    "</constraints>"
)

# Bộ phong cách tiêu đề chọn nhanh ngay trên trang Upload
TITLE_STYLES = {
    "auto": {
        "label": "🤖 Tự động (AI tự nhận diện thể loại)",
        "prompt": None,  # Dùng prompt ở trang Thiết lập hoặc WORLDCLASS_VIRAL_PROMPT
    },
    "sinh_ton_100_ngay": {
        "label": "🏕️ Sinh tồn / Thử thách 100 ngày",
        "prompt": SINH_TON_100_NGAY_PROMPT,
    },
    "tam_ly_suc_khoe": {
        "label": "🧠 Tâm lý học & Sức khỏe chiều sâu",
        "prompt": SUC_KHOE_PROMPT,
    },
    "meo_vat_kien_thuc": {
        "label": "💡 Mẹo vặt / Kiến thức / Sự thật thú vị",
        "prompt": (
            WORLDCLASS_VIRAL_PROMPT
            + "\n<style_focus>Tập trung mạnh vào góc Mẹo vặt / Kiến thức / Sự thật ít ai biết: "
            "lợi ích tức thì, con số cụ thể, phơi bày sai lầm 90% người mắc phải.</style_focus>"
        ),
    },
    "hai_huoc_drama": {
        "label": "🎭 Kể chuyện / Drama / Giải trí",
        "prompt": (
            WORLDCLASS_VIRAL_PROMPT
            + "\n<style_focus>Tập trung mạnh vào góc Kể chuyện / Giải trí / Drama: "
            "mở đầu bằng tình huống ngang trái hoặc cao trào, giữ twist tới cuối, ngôn từ đời thường tự nhiên.</style_focus>"
        ),
    },
    "tai_chinh_cong_nghe": {
        "label": "📈 Tài chính / Kinh doanh / Công nghệ",
        "prompt": (
            WORLDCLASS_VIRAL_PROMPT
            + "\n<style_focus>Tập trung mạnh vào góc Tài chính / Công nghệ / Kinh doanh: "
            "thực chiến, bí mật người trong ngành, cảnh báo mất tiền/cơ hội hoặc bước nhảy hiệu suất.</style_focus>"
        ),
    },
    "custom": {
        "label": "⚙️ Dùng prompt tùy chỉnh ở trang Thiết lập",
        "prompt": "__CUSTOM__",
    },
}

# Các mẫu prompt nhanh (chọn ở trang Thiết lập)
PROMPT_PRESETS = {
    "chuyen_gia_viral": {
        "label": "🏆 Chuyên gia Top 0.0001% (Tự nhận diện thể loại, đa ngôn ngữ)",
        "prompt": WORLDCLASS_VIRAL_PROMPT,
    },
    "sinh_ton_100_ngay": {
        "label": "🏕️ Sinh tồn / Thử thách 100 ngày (Survival Challenge)",
        "prompt": SINH_TON_100_NGAY_PROMPT,
    },
    "suc_khoe": {"label": "🧠 Kênh sức khỏe (tâm lý học)", "prompt": SUC_KHOE_PROMPT},
    "mac_dinh": {
        "label": "⚡ Ngắn gọn (nhanh, chuẩn)",
        "prompt": (
            "Viết MỘT tiêu đề {language} THẬT HẤP DẪN, gây tò mò, dùng hook mạnh, "
            "kèm 2-3 hashtag ở cuối, TỐI ĐA 100 ký tự. Nếu có khung hình, ưu tiên "
            "nội dung thực tế trong video; tên file chỉ để tham khảo.\n"
            "Chủ đề: {subject}\nĐịnh dạng: {kind}\nThời lượng: {duration}s, tỉ lệ {aspect}\n"
            "Tags: {tags}\nMô tả: {description}"
        ),
    },
}


def read_ai_config() -> dict:
    try:
        with open(config.AI_CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"provider": "heuristic", "api_key": "", "prompt": "", "model": ""}


def write_ai_config(provider: str, api_key: str, prompt: str = None,
                    language: str = None, model: str = None) -> None:
    import os
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    current = read_ai_config()
    provider_keys = dict(current.get("provider_keys") or {})
    if current.get("provider") and current.get("api_key"):
        provider_keys.setdefault(current["provider"], current["api_key"])
    if provider and api_key:
        provider_keys[provider] = api_key
    data = {"provider": provider, "api_key": api_key, "provider_keys": provider_keys}
    if prompt is not None:
        data["prompt"] = prompt
    elif "prompt" in current:
        data["prompt"] = current["prompt"]
    if language is not None:
        data["language"] = language
    elif "language" in current:
        data["language"] = current["language"]
    if model is not None:
        data["model"] = model.strip()
    elif "model" in current and current.get("provider") == provider:
        data["model"] = current["model"]
    with open(config.AI_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def ai_config_status() -> dict:
    cfg = read_ai_config()
    name = cfg.get("provider", "heuristic")
    meta = _provider_meta(name)
    active_model = (cfg.get("model") or "").strip() or meta.get("model", "")
    return {
        "provider": name,
        "provider_label": meta.get("label", name),
        "has_key": bool(cfg.get("api_key", "")),
        "kind": meta.get("kind"),
        "free": bool(meta.get("free", False)),
        "vision": bool(meta.get("vision", False)),
        "model": active_model,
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


_NOISE_PREFIX_RE = re.compile(
    r"(?:\(\s*\d+\s*\)\s*)?"
    r"\b(?:facebook|fb|tiktok|reels?|instagram|ig|youtube|yt|douyin|video|clip|reel)\b"
    r"(?:\s*\[\s*\d+\s*\])?",
    re.IGNORECASE,
)


def _strip_metrics(text: str, remove_hashtags: bool = True) -> str:
    """Loại bỏ số lượt xem, lượt tương tác, dãy số ID thừa khỏi chuỗi."""
    if not text:
        return text
    text = _METRIC_RE.sub(" ", text)
    # Dọn bracket ID kiểu [772814235856229] hoặc (1)
    text = re.sub(r"\[\s*\d{4,}\s*\]", " ", text)
    text = re.sub(r"^\s*\(\s*\d+\s*\)\s*", "", text)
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
def _resolve_language(language: str = None) -> str:
    """Chuẩn hóa mã ngôn ngữ; nếu không truyền thì đọc từ config."""
    if language and language in LANGUAGES:
        return language
    cfg_lang = read_ai_config().get("language", "vi")
    return cfg_lang if cfg_lang in LANGUAGES else "vi"


def _resolve_prompt_for_style(title_style: str = None, cfg: dict = None) -> str:
    """Chọn prompt phù hợp theo phong cách tiêu đề người dùng chọn."""
    cfg = cfg if cfg is not None else read_ai_config()
    style = (title_style or "auto").strip()
    meta = TITLE_STYLES.get(style)
    if meta and meta.get("prompt") == "__CUSTOM__":
        return (cfg.get("prompt") or "").strip() or DEFAULT_PROMPT
    if meta and meta.get("prompt"):
        return meta["prompt"]
    # "auto": ưu tiên prompt mặc định tự nhận diện thể loại (hoặc prompt custom nếu đã đặt)
    return (cfg.get("prompt") or "").strip() or DEFAULT_PROMPT


def suggest_titles(video_probe: dict, filename: str, tags=None,
                   description: str = "", video_frames=None, trends=None,
                   language: str = None, video_audio: bytes = None,
                   title_style: str = None) -> list:
    """Trả về danh sách tiêu đề gợi ý cho video."""
    titles, _ = suggest_titles_with_status(
        video_probe, filename, tags, description, video_frames, trends,
        language=language, video_audio=video_audio, title_style=title_style,
    )
    return titles


def suggest_titles_with_status(video_probe: dict, filename: str, tags=None,
                               description: str = "", video_frames=None,
                               trends=None, language: str = None,
                               video_audio: bytes = None,
                               title_style: str = None) -> tuple:
    """Gợi ý tiêu đề và cho biết AI bên ngoài có tạo được kết quả hay không."""
    kind = video_probe.get("kind", "long")
    lang = _resolve_language(language)
    cfg = read_ai_config()
    provider = cfg.get("provider", "heuristic")
    api_key = cfg.get("api_key", "")
    meta = _provider_meta(provider)

    if meta["kind"] != "heuristic" and api_key:
        try:
            titles = _call_api_provider(provider, api_key, video_probe,
                                        filename, tags, description,
                                        video_frames, trends, language=lang,
                                        video_audio=video_audio,
                                        title_style=title_style)
            if titles:
                return [clean_title(title) for title in titles[:5]], True
        except Exception as exc:  # noqa: BLE001
            print(f"[AI] {provider} lỗi, fallback heuristic: {exc}")

    return _heuristic(filename, kind, video_probe, tags, description, language=lang), False


def generate_title(video_probe: dict, filename: str, tags=None,
                   description: str = "", video_frames=None,
                   trends=None, language: str = None,
                   video_audio: bytes = None,
                   title_style: str = None) -> str:
    """Sinh MỘT tiêu đề hấp dẫn (có hashtag) tối đa 100 ký tự.

    Dùng cho batch upload: mỗi video được gợi ý 1 tiêu đề nhanh.
    """
    title, _ = generate_title_with_status(
        video_probe, filename, tags, description, video_frames, trends,
        language=language, video_audio=video_audio, title_style=title_style,
    )
    return title


def generate_title_with_status(video_probe: dict, filename: str, tags=None,
                               description: str = "", video_frames=None,
                               trends=None, language: str = None,
                               video_audio: bytes = None,
                               title_style: str = None) -> tuple:
    """Sinh tiêu đề và cho biết AI bên ngoài có tạo được kết quả hay không."""
    kind = video_probe.get("kind", "long")
    lang = _resolve_language(language)
    cfg = read_ai_config()
    provider = cfg.get("provider", "heuristic")
    api_key = cfg.get("api_key", "")
    meta = _provider_meta(provider)

    if meta["kind"] != "heuristic" and api_key:
        try:
            title = _call_api_single(provider, api_key, video_probe,
                                     filename, tags, description,
                                     video_frames, trends, language=lang,
                                     video_audio=video_audio,
                                     title_style=title_style)
            if title:
                return clean_title(title), True
        except Exception as exc:  # noqa: BLE001
            print(f"[AI] {provider} lỗi, fallback heuristic: {exc}")

    return _heuristic_single(filename, kind, video_probe, tags, description, language=lang), False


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
    """Tách từ khóa từ tên file: bỏ đuôi, dấu gạch, tiền tố rác, viết hoa từng từ."""
    name = os.path.splitext(_strip_metrics(filename))[0]
    name = _NOISE_PREFIX_RE.sub(" ", name)
    name = re.sub(r"[\[\]()]+", " ", name)
    # Thay dấu phân tách bằng khoảng trắng
    name = re.sub(r"[-_.]+", " ", name)
    name = re.sub(r"\b\d{4,}\b", "", name)  # bỏ năm/ID dài
    words = [w for w in name.split() if len(w) > 1]
    if not words:
        return "video"
    # Viết hoa
    return " ".join(w[:1].upper() + w[1:] for w in words)


_LANG_HOOKS_SHORT = {
    "vi": ["Sự thật ít ai để ý", "Khoảnh khắc đáng nhớ", "Điều khiến ai cũng dừng lại", "Mẹo cực hay"],
    "en": ["What nobody noticed", "Wait for the twist", "Most people miss this", "Unbelievable moment"],
    "ja": ["誰も気づかなかった瞬間", "意外と知らない真実", "これは見逃せない", "まさかの展開"],
    "ko": ["아무도 몰랐던 반전", "놓치면 아까운 순간", "진짜 핵심은 여기", "생각보다 큰 차이"],
    "zh": ["大多数人都忽略的细节", "没想到结果是这样", "关键就在这一刻", "看完豁然开朗"],
    "zh-TW": ["大多數人都忽略的細節", "沒想到結果是這樣", "關鍵就在這一刻", "看完豁然開朗"],
    "es": ["Lo que nadie nota", "Nadie esperaba esto", "El detalle clave", "Momento increíble"],
    "fr": ["Ce que personne ne voit", "Personne ne s'y attendait", "Le détail qui change tout"],
    "de": ["Was kaum jemand bemerkt", "Damit rechnet niemand", "Der entscheidende Moment"],
    "pt": ["O que ninguém percebe", "Ninguém esperava isso", "O detalhe que muda tudo"],
    "th": ["สิ่งที่หลายคนไม่ทันสังเกต", "จุดเปลี่ยนที่คาดไม่ถึง", "เรื่องจริงที่ต้องรู้"],
    "id": ["Hal yang jarang disadari", "Momen tak terduga", "Fakta yang sering terlewat"],
}

_LANG_HASHTAGS_SHORT = {
    "vi": "#Shorts #xuhuong #fyp",
    "en": "#Shorts #trending #fyp",
    "ja": "#Shorts #おすすめ #バズり",
    "ko": "#Shorts #추천 #이슈",
    "zh": "#Shorts #热门 #推荐",
    "zh-TW": "#Shorts #熱門 #推薦",
    "es": "#Shorts #parati #viral",
    "fr": "#Shorts #pourtoi #tendance",
    "de": "#Shorts #fürdich #trend",
    "pt": "#Shorts #paravoce #viral",
    "th": "#Shorts #มาแรง #fyp",
    "id": "#Shorts #fyp #trending",
}

_LANG_HASHTAGS_LONG = {
    "vi": "#kienthuc #xuhuong",
    "en": "#explained #guide",
    "ja": "#解説 #まとめ",
    "ko": "#정보 #꿀팁",
    "zh": "#科普 #干货",
    "zh-TW": "#科普 #乾貨",
    "es": "#guia #aprende",
    "fr": "#guide #astuces",
    "de": "#tipps #wissen",
    "pt": "#guia #dicas",
    "th": "#ความรู้ #แนะนำ",
    "id": "#edukasi #tips",
}


def _heuristic(filename, kind, probe, tags, description, language: str = "vi") -> list:
    subject = _clean_words(filename)
    titles = []
    labels = ["", " | #Shorts" if kind == "short" else ""]
    lang = language if language in LANGUAGES else "vi"

    if kind == "short":
        hooks = _LANG_HOOKS_SHORT.get(lang, _HOOKS_SHORT)
        templates = [f"{subject}"] if subject != "video" else []
        templates += [f"{subject} — {hook}" if subject != "video" else hook for hook in hooks]
    else:
        templates = [
            f"{subject} | {hook}" if subject != "video" else hook for hook in _HOOKS_LONG
        ]

    for i, t in enumerate(templates[:6]):
        titles.append(t.strip() + labels[i % len(labels)])

    return [clean_title(t) for t in titles if t.strip()][:5]


_SHORT_HASHTAGS = "#Shorts #fyp #xuhuong"
_LONG_HASHTAGS = "#hướng_dẫn #mẹo_hay"


def _heuristic_single(filename, kind, probe, tags, description, language: str = "vi") -> str:
    """Sinh 1 tiêu đề hấp dẫn (có hashtag) ≤ 100 ký tự, không cần key."""
    subject = _clean_words(filename)
    lang = language if language in LANGUAGES else "vi"

    # Lấy thêm từ khóa từ tags để tiêu đề "chạm" hơn
    extra = ""
    if tags:
        extra_words = [_strip_metrics(t) for t in tags]
        extra_words = [t for t in extra_words if 2 <= len(t) <= 15]
        extra = " ".join(extra_words[:2]).strip()
    if extra:
        subject = extra if subject == "video" else f"{subject} {extra}"

    if kind == "short":
        hooks = _LANG_HOOKS_SHORT.get(lang, _HOOKS_SHORT)
        hashtags = _LANG_HASHTAGS_SHORT.get(lang, _SHORT_HASHTAGS)
        hook = random.choice(hooks)
        base = f"{hook} {hashtags}" if subject == "video" else f"{subject} — {hook} {hashtags}"
    else:
        hashtags = _LANG_HASHTAGS_LONG.get(lang, _LONG_HASHTAGS)
        hook = random.choice(["Hướng dẫn đầy đủ", "Bí quyết", "Chi tiết A-Z",
                              "Góc nhìn mới", "Kinh nghiệm thực tế"])
        base = f"{hook} {hashtags}" if subject == "video" else f"{subject} | {hook} {hashtags}"

    return clean_title(base)
# ---------------------------------------------------------------------------
# Providers qua REST (không cần thêm thư viện)
# ---------------------------------------------------------------------------
def _call_api_provider(provider, api_key, probe, filename, tags, description,
                       video_frames=None, trends=None, language: str = None,
                       video_audio: bytes = None, title_style: str = None) -> list:
    kind = probe.get("kind", "long")
    duration = probe.get("duration", 0) or 0
    aspect = probe.get("aspect", "?")
    subject = _clean_words(filename)

    lang = _resolve_language(language)
    lang_label = LANGUAGES.get(lang, LANGUAGES["vi"])["label"]
    style_meta = TITLE_STYLES.get((title_style or "auto").strip(), TITLE_STYLES["auto"])
    style_note = (
        f"Phong cách bắt buộc: {style_meta['label']}. "
        if title_style and title_style not in ("auto", "custom")
        else ""
    )
    if title_style == "sinh_ton_100_ngay":
        style_note += (
            "Ưu tiên cấu trúc thử thách sinh tồn / 100 ngày (VD: '100 Ngày Sinh Tồn...', "
            "'Ngày 1 → 100...', nhấn độ khắc nghiệt, mối nguy & bước ngoặt thật trong video). "
        )

    system = (
        "Bạn là chuyên gia chiến lược tiêu đề YouTube đẳng cấp Top 0.0001% thế giới. "
        f"{_video_grounding_instruction(video_frames, video_audio)} "
        "Luôn trả về ĐÚNG định dạng JSON: {\"titles\": [\"...\", \"...\", ...]}. "
        "Chỉ trả về JSON, không thêm gì khác."
    )
    short_note = "Thêm '#Shorts' ở cuối mỗi tiêu đề." if kind == "short" else ""
    clean_tags = ", ".join(_strip_metrics(tag) for tag in (tags or []))
    clean_description = _strip_metrics(description or "")
    user = (
        f"{style_note}"
        f"Áp dụng tư duy Top 0.0001% Strategist (Nghe kỹ lời thoại + xem khung hình để nắm "
        f"đúng cốt truyện/nghịch lý/twist thật sự + 40 ký tự đầu quyết định CTR + Ngôn ngữ bản xứ {lang_label}, "
        f"KHÔNG dịch máy, CẤM tiêu đề mơ hồ cụt lủn như 'Bạn đã bao giờ tự hỏi...', 'Xem đến cuối', 'Viral', 'Facebook').\n"
        f"Viết 5 tiêu đề {lang_label} sắc sảo theo 5 góc khác nhau "
        f"(Curiosity Gap cụ thể, Contrarian/Cảnh báo, Lợi ích/Biến đổi, Đồng cảm tâm lý, Micro-Story), "
        f"mỗi tiêu đề TỐI ĐA 100 ký tự và kèm 2-3 hashtag đúng thể loại ở cuối.\n"
        f"Định dạng: {'Short dọc' if kind == 'short' else 'Long ngang'} | "
        f"Thời lượng: {duration:.0f}s, tỉ lệ {aspect}\n"
        f"Tags: {clean_tags}\nMô tả: {clean_description[:200]}\n"
        f"Tên file (chỉ tham khảo phụ): {subject}\n{short_note}"
    )
    user = _add_trend_context(user, trends)
    return _call_provider_text(provider, api_key, system, user, video_frames, video_audio=video_audio)


# ---------------------------------------------------------------------------
# Thread-safe LRU + TTL cache & mathematical Title Scoring Algorithm
# ---------------------------------------------------------------------------
_TITLE_CACHE = OrderedDict()
_TITLE_CACHE_LOCK = threading.Lock()
_TITLE_CACHE_MAX = 512
_TITLE_CACHE_TTL = 3600  # 1 giờ

_RETRYABLE_HTTP = (429, 500, 502, 503, 504)
_SLOP_RE = re.compile(
    r"\b(xem đến cuối|bạn sẽ bất ngờ|must watch|don't miss|click here|facebook|\(1\)|viral)\b",
    re.IGNORECASE,
)
_CURIOSITY_RE = re.compile(
    r"(\?|!|tại sao|sự thật|bí mật|ít ai|đừng|sai lầm|cảnh báo|ngược lại|không ngờ|lật|"
    r"why|secret|truth|never|mistake|nobody|hidden|actually|shock|twist|"
    r"なぜ|真実|秘密|注意|意外|왜|진실|비밀|주의|반전)",
    re.IGNORECASE,
)


def _cache_key(provider, model, language, kind, subject, tags, description,
               prompt, video_frames=None, video_audio: bytes = None) -> str:
    h = hashlib.blake2b(digest_size=20)
    parts = [
        str(provider or ""),
        str(model or ""),
        str(language or ""),
        str(kind or ""),
        str(subject or ""),
        ",".join(str(t) for t in (tags or [])),
        str(description or "")[:200],
        str(prompt or ""),
    ]
    for p in parts:
        h.update(p.encode("utf-8", errors="ignore"))
        h.update(b"\x1f")
    if video_frames:
        h.update(f"frames:{len(video_frames)}:".encode("ascii"))
        for fr in video_frames:
            h.update(hashlib.blake2b(fr, digest_size=8).digest())
    if video_audio:
        h.update(b"audio:")
        h.update(hashlib.blake2b(video_audio, digest_size=8).digest())
    return h.hexdigest()


def _cache_get(key: str):
    now = time.monotonic()
    with _TITLE_CACHE_LOCK:
        entry = _TITLE_CACHE.get(key)
        if not entry:
            return None
        ts, val = entry
        if now - ts > _TITLE_CACHE_TTL:
            _TITLE_CACHE.pop(key, None)
            return None
        _TITLE_CACHE.move_to_end(key)
        return val


def _cache_set(key: str, val) -> None:
    now = time.monotonic()
    with _TITLE_CACHE_LOCK:
        _TITLE_CACHE[key] = (now, val)
        _TITLE_CACHE.move_to_end(key)
        while len(_TITLE_CACHE) > _TITLE_CACHE_MAX:
            _TITLE_CACHE.popitem(last=False)


def score_title(title: str, kind: str = "short") -> float:
    """Chấm điểm CTR / độ sạch của tiêu đề (0..100) để tự chọn ứng viên tốt nhất."""
    text = str(title or "").strip()
    if not text:
        return 0.0
    score = 50.0
    length = len(text)
    # 1. Khoảng độ dài vàng (hiển thị đẹp trên mobile)
    if 38 <= length <= 88:
        score += 18.0
    elif 24 <= length <= 100:
        score += 10.0
    else:
        score -= 10.0
    # 2. Hook / Curiosity ở 48 ký tự đầu (First-40 mobile rule)
    front = text[:48]
    if _CURIOSITY_RE.search(front):
        score += 16.0
    elif _CURIOSITY_RE.search(text):
        score += 8.0
    # 3. Con số cụ thể tăng khả năng dừng lướt
    if re.search(r"\b\d{1,3}\b", front):
        score += 6.0
    # 4. Hashtag gọn chuẩn (2-3 hashtag, có #Shorts cho Short)
    tags = re.findall(r"#[A-Za-z0-9_\u00C0-\u024F\u1E00-\u1EFF\u3040-\u9FFF\uAC00-\uD7AF]+", text)
    if 2 <= len(tags) <= 3:
        score += 8.0
    elif len(tags) == 1:
        score += 3.0
    elif len(tags) > 4:
        score -= 8.0
    if kind == "short" and any(t.lower() == "#shorts" for t in tags):
        score += 4.0
    # 5. Anti-slop penalty
    slop_hits = len(_SLOP_RE.findall(text))
    score -= slop_hits * 12.0
    letters = [c for c in text if c.isalpha()]
    if len(letters) >= 12 and sum(1 for c in letters if c.isupper()) / len(letters) > 0.75:
        score -= 12.0
    return max(0.0, min(100.0, round(score, 1)))


def rank_titles(titles: list, kind: str = "short") -> list:
    """Sắp xếp danh sách tiêu đề theo điểm CTR giảm dần, loại trùng lặp."""
    seen = set()
    unique = []
    for t in titles or []:
        c = clean_title(t)
        key = c.lower()
        if c and key not in seen:
            seen.add(key)
            unique.append(c)
    unique.sort(key=lambda t: score_title(t, kind=kind), reverse=True)
    return unique


def _call_api_single(provider, api_key, probe, filename, tags, description,
                     video_frames=None, trends=None, language: str = None,
                     video_audio: bytes = None, title_style: str = None) -> str:
    """Gọi provider để lấy MỘT tiêu đề duy nhất (có cache + audio/vision + style + chấm điểm)."""
    kind = probe.get("kind", "long")
    cfg = read_ai_config()
    prompt = _resolve_prompt_for_style(title_style, cfg)
    lang = _resolve_language(language)
    meta = _provider_meta(provider)
    model = (cfg.get("model") or "").strip() or meta.get("model", "")

    key = _cache_key(
        provider, model, lang, kind, filename, tags, description, prompt,
        video_frames, video_audio=video_audio,
    )
    cached = _cache_get(key)
    if cached:
        return cached

    system = (
        "Bạn là chuyên gia chiến lược tiêu đề YouTube đẳng cấp Top 0.0001% thế giới. "
        f"{_video_grounding_instruction(video_frames, video_audio)} "
        "Luôn trả về ĐÚNG định dạng JSON: {\"titles\": [\"<tiêu đề>\"]}. "
        "Chỉ 1 tiêu đề chiến thắng, không thêm gì khác."
    )
    user = _fill_prompt(prompt, probe, filename, tags, description, lang)
    user = _add_trend_context(user, trends)
    titles = _call_provider_text(
        provider, api_key, system, user, video_frames, video_audio=video_audio
    )
    if not titles:
        return ""
    best = rank_titles(titles, kind=kind)[0]
    _cache_set(key, best)
    return best


def _video_grounding_instruction(video_frames, video_audio: bytes = None) -> str:
    if video_audio and video_frames:
        return (
            "HÃY NGHE KỸ ÂM THANH LỜI THOẠI và xem khung hình video đính kèm để nắm chính xác "
            "cốt truyện, sự thật, nhân vật và cú twist; KHÔNG đoán mò từ tên file và KHÔNG bịa chi tiết."
        )
    if video_audio:
        return (
            "HÃY NGHE KỸ ÂM THANH LỜI THOẠI đính kèm để nắm chính xác nội dung, câu chuyện và điểm đắt giá "
            "của video; KHÔNG bịa chi tiết không có thật."
        )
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


def _invoke_single_model(meta: dict, api_key: str, system: str, user: str,
                         video_frames=None, video_audio: bytes = None) -> list:
    kind = meta.get("kind")
    if kind == "gemini":
        return _gemini(meta, api_key, system, user, video_frames, video_audio=video_audio)
    if kind == "openai":
        return _openai_compatible(meta, api_key, system, user)
    return []


def _call_provider_text(provider, api_key, system, user,
                        video_frames=None, model_override: str = None,
                        video_audio: bytes = None) -> list:
    """Gọi AI provider; tự động chuyển model dự phòng cùng hãng hoặc provider dự phòng khác khi gặp 429/hết token."""
    base_meta = _provider_meta(provider)
    cfg = read_ai_config()
    chosen_model = (model_override or "").strip() or (
        (cfg.get("model") or "").strip() if cfg.get("provider") == provider else ""
    ) or base_meta.get("model", "")

    # Nếu gọi test đích danh 1 model thì không failover sang model khác
    if model_override:
        meta = dict(base_meta)
        meta["model"] = chosen_model
        return _invoke_single_model(meta, api_key, system, user, video_frames, video_audio=video_audio)

    # Danh sách model dự phòng trong cùng provider (VD: gemini-2.5-flash -> gemini-2.5-flash-lite -> gemini-2.0-flash)
    candidate_models = []
    if chosen_model:
        candidate_models.append(chosen_model)
    for m_id, _ in (base_meta.get("models") or []):
        if m_id and m_id not in candidate_models:
            candidate_models.append(m_id)

    last_exc = None
    for m_id in candidate_models:
        meta = dict(base_meta)
        meta["model"] = m_id
        try:
            res = _invoke_single_model(meta, api_key, system, user, video_frames, video_audio=video_audio)
            if res:
                return res
        except urllib.error.HTTPError as exc:
            last_exc = exc
            # 429 (hết quota/RPM), 503 (quá tải), 402 (hết credit) -> thử model dự phòng tiếp theo
            if exc.code in (429, 503, 502, 500, 402):
                print(f"[AI] {provider}/{m_id} bị HTTP {exc.code}, tự chuyển model dự phòng...")
                continue
            raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            continue

    # Nếu tất cả model của provider chính đều hết token -> tự thử các provider dự phòng đã lưu key
    backup_keys = dict(cfg.get("provider_keys") or {})
    for bk_provider, bk_key in backup_keys.items():
        if not bk_key or bk_provider == provider or bk_provider == "heuristic":
            continue
        bk_meta = dict(_provider_meta(bk_provider))
        if bk_meta.get("kind") == "heuristic":
            continue
        try:
            res = _invoke_single_model(bk_meta, bk_key, system, user, video_frames, video_audio=video_audio)
            if res:
                print(f"[AI] Đã tự failover sang provider dự phòng: {bk_provider}")
                return res
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            continue

    if last_exc:
        raise last_exc
    return []


def test_ai_connection(provider: str, api_key: str = None,
                       model: str = None) -> tuple:
    """Kiểm tra nhanh kết nối & API key với provider AI.

    Trả về (ok: bool, message: str, sample_title: str).
    """
    meta = _provider_meta(provider)
    if meta.get("kind") == "heuristic":
        return True, "Đang dùng Heuristic offline (không cần API key).", ""
    cfg = read_ai_config()
    key = (api_key or "").strip() or (cfg.get("api_key") or "").strip()
    if not key:
        return False, "Chưa có API key. Hãy dán key miễn phí rồi bấm kiểm tra lại.", ""
    active_model = (model or "").strip() or meta.get("model", "")
    system = 'Trả về ĐÚNG JSON: {"titles": ["<1 tiêu đề ngắn tiếng Việt>"]}. Không thêm gì khác.'
    user = "Viết 1 tiêu đề Short cực ngắn thử kết nối về mẹo tiết kiệm pin điện thoại kèm #Shorts."
    try:
        titles = _call_provider_text(
            provider, key, system, user, video_frames=None, model_override=active_model
        )
        if not titles:
            return False, "Kết nối được nhưng model không trả về tiêu đề hợp lệ.", ""
        return True, f"Kết nối {meta.get('label', provider)} ({active_model}) thành công!", clean_title(titles[0])
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="ignore")[:220]
        except Exception:  # noqa: BLE001
            pass
        return False, f"Lỗi HTTP {exc.code}: {body or exc.reason}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"Không kết nối được: {exc}", ""


def optimize_title_ideas(raw_title: str, language: str = None, kind: str = "short",
                         tags=None, description: str = "") -> dict:
    """Tối ưu nhanh một tiêu đề / ý tưởng thành 5 phương án viral.

    Dùng API AI đang cấu hình (hoặc fallback Heuristic nếu chưa có key).
    """
    lang = _resolve_language(language)
    probe = {"kind": "short" if kind == "short" else "long", "duration": 45 if kind == "short" else 600, "aspect": "9:16" if kind == "short" else "16:9"}
    titles, ai_used = suggest_titles_with_status(
        probe, raw_title or "video", tags=tags or [], description=description or "",
        video_frames=None, trends=None, language=lang,
    )
    angles = [
        "Curiosity Gap",
        "Contrarian / Cảnh báo",
        "Lợi ích / Biến đổi",
        "Đồng cảm cảm xúc",
        "Micro-Story",
    ]
    cfg_status = ai_config_status()
    return {
        "ok": True,
        "ai_used": ai_used,
        "provider": cfg_status["provider"],
        "provider_label": cfg_status["provider_label"],
        "model": cfg_status["model"],
        "language": lang,
        "results": [
            {"title": t, "angle": angles[i % len(angles)], "length": len(t)}
            for i, t in enumerate(titles[:5])
        ],
        "warning": (
            None if ai_used else (
                "Chưa có API key cho AI — đang hiển thị gợi ý dự phòng. "
                "Thêm API key miễn phí (Gemini / Groq / OpenRouter / GitHub Models) để tối ưu thật!"
            )
        ),
    }


_DISCOVER_TAGS = {
    "vi": {
        "short": ["shorts", "xuhuong", "fyp", "viral", "meohay", "suthat", "kienthuc", "bimat", "trending", "xemngay"],
        "long": ["kienthuc", "huongdan", "chiasse", "kinhnghiem", "biquyet", "xuhuong", "meohay", "phattrienbanthan"],
    },
    "en": {
        "short": ["shorts", "viral", "fyp", "trending", "lifehacks", "didyouknow", "mindset", "tips", "mustwatch"],
        "long": ["tutorial", "explained", "guide", "tips", "secrets", "deepdive", "howto", "trending"],
    },
    "ja": {
        "short": ["shorts", "おすすめ", "バズり", "雑学", "豆知識", "トレンド", "必見"],
        "long": ["解説", "まとめ", "ノウハウ", "完全版", "おすすめ"],
    },
    "ko": {
        "short": ["shorts", "추천", "꿀팁", "이슈", "트렌드", "반전", "알쓸신잡"],
        "long": ["정보", "꿀팁", "총정리", "가이드", "리뷰"],
    },
    "zh": {
        "short": ["shorts", "热门", "推荐", "干货", "冷知识", "涨知识", "必看"],
        "long": ["科普", "干货", "教程", "深度解析", "分享"],
    },
    "zh-TW": {
        "short": ["shorts", "熱門", "推薦", "乾貨", "冷知識", "漲知識", "必看"],
        "long": ["科普", "乾貨", "教學", "深度解析", "分享"],
    },
    "es": {
        "short": ["shorts", "viral", "parati", "fyp", "datoscuriosos", "trucos", "tendencia"],
        "long": ["tutorial", "guia", "consejos", "aprende", "secretos"],
    },
    "fr": {
        "short": ["shorts", "pourtoi", "tendance", "astuce", "savoir", "viral"],
        "long": ["tuto", "guide", "astuces", "explication", "conseils"],
    },
}


def suggest_discoverability_keywords(language: str = None, kind: str = "short",
                                     titles: list = None, limit: int = 12) -> dict:
    """Sinh danh sách từ khóa SEO & hashtag giúp tăng tiếp cận người xem."""
    lang = _resolve_language(language)
    bucket = _DISCOVER_TAGS.get(lang, _DISCOVER_TAGS["vi"])
    base_tags = list(bucket.get("short" if kind == "short" else "long", bucket["short"]))

    # Trích thêm hashtag/từ khóa thực tế xuất hiện trong các tiêu đề vừa tạo
    extracted = []
    seen = set()
    for t in (titles or []):
        for tag in re.findall(r"#([A-Za-z0-9_\u00C0-\u024F\u1E00-\u1EFF\u3040-\u9FFF\uAC00-\uD7AF]+)", str(t)):
            low = tag.lower()
            if len(tag) >= 2 and low not in seen:
                seen.add(low)
                extracted.append(tag)

    combined = []
    used = set()
    for item in extracted + base_tags:
        low = item.lower()
        if low not in used:
            used.add(low)
            combined.append(item)
        if len(combined) >= limit:
            break

    return {
        "language": lang,
        "tags": combined,
        "hashtags": [f"#{t}" for t in combined[:5]],
    }


def _gemini(meta, api_key, system, user, video_frames=None,
            video_audio: bytes = None) -> list:
    model = meta.get("model", "gemini-2.5-flash")
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?key=" + api_key)
    parts = [{"text": user}]
    if video_audio:
        parts.append({
            "inline_data": {
                "mime_type": "audio/mp3",
                "data": base64.b64encode(video_audio).decode("ascii"),
            }
        })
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


def _post_json(url, payload, headers=None, max_retries: int = 3) -> dict:
    """Gửi JSON POST có exponential backoff + jitter khi gặp 429/5xx/lỗi mạng tạm."""
    merged_headers = {"Content-Type": "application/json"}
    if headers:
        merged_headers.update(headers)
    body = json.dumps(payload).encode("utf-8")
    last_exc = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=body, headers=merged_headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in _RETRYABLE_HTTP or attempt >= max_retries:
                raise
            delay = min(8.0, (0.6 * (2 ** attempt)) + random.uniform(0.05, 0.35))
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise
            delay = min(6.0, (0.5 * (2 ** attempt)) + random.uniform(0.05, 0.3))
            time.sleep(delay)
    raise last_exc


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