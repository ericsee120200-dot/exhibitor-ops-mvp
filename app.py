from pathlib import Path
import re
import streamlit as st
from openai import OpenAI
from pypdf import PdfReader
from manual_data import EXHIBITOR_STATUS

st.set_page_config(page_title="Exhibitor Ops AI 助手 (MVP)", page_icon="🎪")
st.title("🎪 Exhibitor Ops AI 營運助手 (Demo)")
st.caption("支援中／英／多語言查詢 • 全量讀取 PDF 並智能檢索 • 常見問題秒回")

if "tickets" not in st.session_state:
    st.session_state.tickets = []
if "messages" not in st.session_state:
    st.session_state.messages = []
if "faq_cache" not in st.session_state:
    # 記錄 (攤位核對狀態, 標準化問題) -> 答案，令重複／常見問題直接秒回
    st.session_state.faq_cache = {}


@st.cache_data(show_spinner=False)
def load_pdf_pages(folder_path: str = "pdfs") -> tuple[list[dict], list[str]]:
    pdf_dir = Path(folder_path)
    if not pdf_dir.exists():
        return [], []

    loaded_files = []
    pages_data = []

    for pdf_file in sorted(pdf_dir.glob("*.pdf")):
        loaded_files.append(pdf_file.name)
        try:
            reader = PdfReader(str(pdf_file))
            for idx, page in enumerate(reader.pages, start=1):
                page_txt = (page.extract_text() or "").strip()
                if page_txt:
                    pages_data.append({
                        "file": pdf_file.name,
                        "page": idx,
                        "text": page_txt,
                    })
        except Exception as e:
            pages_data.append({
                "file": pdf_file.name,
                "page": 0,
                "text": f"讀取失敗：{e}",
            })

    return pages_data, loaded_files


def get_relevant_context(query: str, pages_data: list[dict], top_k: int = 12) -> str:
    if not pages_data:
        return "（目前沒有載入任何 PDF 文件）"

    if len(pages_data) <= top_k:
        return "\n\n".join(
            f"[{p['file']} - 第 {p['page']} 頁]\n{p['text']}" for p in pages_data
        )

    tokens = set(re.findall(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]{1,2}", query.lower()))
    scored_by_file: dict[str, list[tuple[int, int, dict]]] = {}

    for idx, p in enumerate(pages_data):
        text_lower = p["text"].lower()
        score = sum(text_lower.count(t) for t in tokens)
        scored_by_file.setdefault(p["file"], []).append((score, -idx, p))

    for f in scored_by_file:
        scored_by_file[f].sort(reverse=True)

    selected_pages = []
    used_ids = set()

    # 1. 先為每份 PDF 保留最多 4 頁高相關頁面，確保每份文件都有代表
    per_file_quota = max(1, min(4, top_k // max(1, len(scored_by_file))))
    for f, items in scored_by_file.items():
        for _, _, p in items[:per_file_quota]:
            pid = id(p)
            if pid not in used_ids and len(selected_pages) < top_k:
                selected_pages.append(p)
                used_ids.add(pid)

    # 2. 剩餘名額按整體相關度補齊
    all_scored = [item for items in scored_by_file.values() for item in items]
    all_scored.sort(reverse=True)
    for _, _, p in all_scored:
        if len(selected_pages) >= top_k:
            break
        pid = id(p)
        if pid not in used_ids:
            selected_pages.append(p)
            used_ids.add(pid)

    return "\n\n".join(
        f"[{p['file']} - 第 {p['page']} 頁]\n{p['text']}" for p in selected_pages
    )


def normalize_question(q: str) -> str:
    return re.sub(r"\s+", " ", q.strip().lower())


pdf_pages, loaded_pdf_names = load_pdf_pages("pdfs")

with st.sidebar:
    st.header("🔑 攤位身份核對（選填）")
    booth_no = st.text_input("攤位號碼 (如 A101 / B205)").strip().upper()
    verify_code = st.text_input("4位數核對碼 (如 8821 / 3940)", type="password").strip()

    verified_info = "未提供或核對未通過（不可透露任何個別攤位狀態）"
    verified_booth_key = "UNVERIFIED"
    if booth_no in EXHIBITOR_STATUS and EXHIBITOR_STATUS[booth_no]["code"] == verify_code:
        info = EXHIBITOR_STATUS[booth_no]
        verified_info = f"已核對攤位 {booth_no}（{info['company']}，類別：{info['tier']}）：{info['status']}"
        verified_booth_key = f"VERIFIED:{booth_no}"
        st.success(f"已驗證：{booth_no}")
    elif booth_no:
        st.warning("攤位號或核對碼不正確，僅提供 PDF 文件查詢。")

    st.divider()
    st.subheader("📄 已載入 PDF")
    if loaded_pdf_names:
        for name in loaded_pdf_names:
            st.caption(f"• {name}")
        st.caption(f"共 {len(pdf_pages)} 頁已索引")
    else:
        st.caption("暫無 PDF（請放檔案入 GitHub `pdfs/` 資料夾）")

    st.divider()
    st.subheader(f"📋 待跟進工單 ({len(st.session_state.tickets)})")
    for t in st.session_state.tickets:
        st.info(f"**攤位：{t['booth']}**\n問題：{t['question']}")

    if st.session_state.faq_cache:
        st.divider()
        st.caption(f"⚡ 已快取常見問答：{len(st.session_state.faq_cache)} 條")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("請輸入問題（例如：展會取消咁點？ / What are the exhibitor requirements?）"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    cache_key = (verified_booth_key, normalize_question(prompt))

    with st.chat_message("assistant"):
        if cache_key in st.session_state.faq_cache:
            cached_item = st.session_state.faq_cache[cache_key]
            reply = cached_item["reply"]
            if cached_item["escalated"]:
                st.session_state.tickets.append({
                    "booth": booth_no if booth_no else "未提供",
                    "question": prompt,
                })
            st.caption("⚡ 即時快取回覆")
            st.markdown(reply)
            st.session_state.messages.append({"role": "assistant", "content": reply})
        else:
            with st.spinner("檢索 PDF 並查詢中..."):
                relevant_pdf_text = get_relevant_context(prompt, pdf_pages, top_k=12)

                system_instruction = f"""
你係專業嘅「展覽營運 AI 助手」。所有手冊及通告知識必須嚴格來自下方「相關 PDF 文件內容」，唔可以使用任何外部或預設手冊知識。請嚴格遵守以下規則：
1. 【語言一致】：自動偵測用戶提問語言（繁體中文、簡體中文、英文、日文等），並用完全相同語言回答。即使 PDF 係英文，只要用戶問中文，就必須用繁體中文清晰回答，並附上原文重點／條款編號作核對。
2. 【新舊資料覆蓋】：若多份 PDF 之間有衝突或補充（例如日期、條款更改），以較新或最新通告／更新文件為準，並指出來源檔案。
3. 【資料來源】：回答結尾必須用括號標註完全符合原文嘅 PDF 檔名及頁數，例如（來源：en.pdf 第 13 頁）。嚴禁估計或寫錯頁數。
4. 【嚴禁編造】：如果已載入 PDF 及已核對攤位資料都冇明確相關資料，絕對唔可以自己作答或用一般常識頂替！請禮貌表示「現有 PDF 文件暫無相關資料，已為您記錄並轉交營運團隊跟進」，並在回覆最後一行加上標籤：[ESCALATE_TICKET]
5. 【私隱保護】：只有當下方顯示「已核對攤位」時，先可以回答該攤位嘅個別進度；否則一律要求用戶喺左邊輸入正確攤位號同核對碼。
6. 【免責提示】：如涉及截止日期、費用或安全規定，請簡短提醒「最終安排以主辦方最新書面通知為準」。

=== 相關 PDF 文件內容 ===
{relevant_pdf_text}

=== 當前用戶攤位核對狀態 ===
{verified_info}
"""

                client = OpenAI(
                    base_url="https://openrouter.ai/api/v1",
                    api_key=st.secrets["OPENROUTER_API_KEY"],
                )
                completion = client.chat.completions.create(
                    model="openrouter/free",
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": prompt},
                    ],
                )
                reply = completion.choices[0].message.content or ""

                escalated = False
                if "[ESCALATE_TICKET]" in reply:
                    reply = reply.replace("[ESCALATE_TICKET]", "").strip()
                    escalated = True
                    st.session_state.tickets.append({
                        "booth": booth_no if booth_no else "未提供",
                        "question": prompt,
                    })

                st.session_state.faq_cache[cache_key] = {
                    "reply": reply,
                    "escalated": escalated,
                }

                st.markdown(reply)
                st.session_state.messages.append({"role": "assistant", "content": reply})
