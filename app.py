from pathlib import Path
import math
import re
import streamlit as st
from openai import OpenAI
from pypdf import PdfReader
from manual_data import EXHIBITOR_STATUS

st.set_page_config(page_title="Exhibitor Ops AI 助手 (MVP)", page_icon="🎪")
st.title("🎪 Exhibitor Ops AI 營運助手 (Demo)")
st.caption("支援百頁級 PDF 手冊 • 稀有詞加權檢索 • 中英雙語對照 • 常見問題秒回")

if "tickets" not in st.session_state:
    st.session_state.tickets = []
if "messages" not in st.session_state:
    st.session_state.messages = []
if "faq_cache" not in st.session_state:
    st.session_state.faq_cache = {}

# 中英展覽常見術語對照（可隨時按你嘅展會手冊再加）
QUERY_SYNONYMS = {
    "宣傳品": [
        "publicity material", "publicity materials", "stand materials",
        "promotional gifts", "catalogues", "pamphlets", "trolleys",
        "abandoned", "move-in", "move-out", "clause 53", "clause 56"
    ],
    "取消": ["cancel", "cancellation", "cancelled", "postponement", "terminate", "termination", "clause 79"],
    "延期": ["postpone", "postponement", "reschedule", "postponed", "clause 79"],
    "改期": ["postpone", "postponement", "reschedule", "change of date"],
    "退款": ["refund", "return", "monies", "forfeit", "forfeited", "reimburse"],
    "冇得參展": ["terminate", "termination", "ban", "right to exhibit", "forfeited", "close the stand", "clause 76"],
    "終止": ["terminate", "termination", "ban", "right to exhibit", "clause 76", "clause 77", "clause 78"],
    "禁止": ["ban", "prohibit", "forbidden", "terminate", "termination", "trolleys", "clause 76"],
    "圖則": ["drawing", "drawings", "design", "plan", "submission", "raw space", "custom-built"],
    "交圖": ["drawing", "drawings", "design", "plan", "submit", "submission", "deadline"],
    "光地": ["raw space", "custom-built", "space only", "contractor"],
    "標攤": ["shell scheme", "standard booth", "fascia"],
    "楣板": ["fascia", "fascia board", "name board"],
    "電力": ["power", "electricity", "electrical", "voltage", "socket", "amp", "lighting"],
    "水電": ["water", "drainage", "compressed air", "utility", "utilities"],
    "吊點": ["rigging", "suspension", "ceiling", "truss"],
    "高度": ["height", "maximum height", "elevation", "limit"],
    "搭建": ["construction", "build-up", "contractor", "stand fitting", "safety"],
    "搬運": ["handling", "drayage", "move-in", "move-out", "freight", "cargo", "forwarder", "trolleys"],
    "卸貨": ["unloading", "loading", "delivery", "vehicle", "dock", "marshalling"],
    "進場": ["move-in", "build-up", "admission", "badge", "pass"],
    "撤展": ["move-out", "dismantling", "teardown", "removal", "abandoned"],
    "證件": ["badge", "pass", "exhibitor pass", "contractor pass", "registration"],
    "保險": ["insurance", "liability", "indemnity", "public liability", "damage"],
    "消防": ["fire", "flame", "retardant", "extinguisher", "safety", "hazardous"],
    "噪音": ["noise", "sound", "decibel", "audio", "amplifier"],
    "違規": ["breach", "penalty", "terminate", "termination", "violation", "deposit", "clause 76"],
    "按金": ["deposit", "performance bond", "security deposit", "refund", "forfeited"],
}

STOP_TOKENS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "will", "shall", "may", "can", "not", "all", "any", "other", "such",
    "exhibition", "exhibitor", "exhibitors", "organiser", "organizer",
    "的", "了", "在", "是", "有", "和", "與", "及", "或", "請", "問", "點", "咁", "幾", "時", "咩",
}


def tokenize(text: str) -> list[str]:
    text_l = text.lower()
    en_tokens = re.findall(r"[a-z0-9]{2,}", text_l)
    zh_chars = "".join(re.findall(r"[\u4e00-\u9fff]", text_l))
    zh_tokens = []
    for n in (1, 2, 3):
        if len(zh_chars) >= n:
            for i in range(len(zh_chars) - n + 1):
                gram = zh_chars[i : i + n]
                if gram not in STOP_TOKENS:
                    zh_tokens.append(gram)
    return [t for t in en_tokens + zh_tokens if t not in STOP_TOKENS]


def split_page_into_chunks(text: str, chunk_size: int = 850, overlap: int = 150) -> list[str]:
    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(cleaned) <= chunk_size:
        return [cleaned] if cleaned else []

    chunks = []
    start = 0
    while start < len(cleaned):
        end = start + chunk_size
        chunks.append(cleaned[start:end])
        if end >= len(cleaned):
            break
        start = end - overlap
    return chunks


@st.cache_data(show_spinner=False)
def load_pdf_chunks(folder_path: str = "pdfs") -> tuple[list[dict], list[str], int]:
    pdf_dir = Path(folder_path)
    if not pdf_dir.exists():
        return [], [], 0

    loaded_files = []
    chunks_data = []
    total_pages = 0

    for pdf_file in sorted(pdf_dir.glob("*.pdf")):
        loaded_files.append(pdf_file.name)
        try:
            reader = PdfReader(str(pdf_file))
            total_pages += len(reader.pages)
            for idx, page in enumerate(reader.pages, start=1):
                page_txt = (page.extract_text() or "").strip()
                if not page_txt:
                    continue
                lines = [ln.strip() for ln in page_txt.splitlines() if ln.strip()]
                header_text = " ".join(lines[:4]).lower()
                for c_idx, chunk_txt in enumerate(split_page_into_chunks(page_txt), start=1):
                    tokens = tokenize(chunk_txt)
                    chunks_data.append({
                        "file": pdf_file.name,
                        "page": idx,
                        "chunk": c_idx,
                        "text": chunk_txt,
                        "text_lower": chunk_txt.lower(),
                        "header_lower": header_text,
                        "token_set": set(tokens),
                    })
        except Exception as e:
            chunks_data.append({
                "file": pdf_file.name,
                "page": 0,
                "chunk": 0,
                "text": f"讀取失敗：{e}",
                "text_lower": "",
                "header_lower": "",
                "token_set": set(),
            })

    return chunks_data, loaded_files, total_pages


def expand_query(query: str) -> tuple[set[str], list[str]]:
    q_lower = query.lower()
    tokens = set(tokenize(q_lower))
    phrases = []

    for zh_term, en_terms in QUERY_SYNONYMS.items():
        if zh_term in q_lower:
            tokens.update(tokenize(zh_term))
            for term in en_terms:
                t_low = term.lower()
                if " " in t_low:
                    phrases.append(t_low)
                tokens.update(tokenize(t_low))

    return tokens, phrases


def get_relevant_chunks(query: str, chunks_data: list[dict], top_k: int = 28) -> list[dict]:
    if not chunks_data:
        return []
    if len(chunks_data) <= top_k:
        return chunks_data

    q_tokens, q_phrases = expand_query(query)
    if not q_tokens and not q_phrases:
        return chunks_data[:top_k]

    total_docs = len(chunks_data)
    doc_freq = {
        t: sum(1 for c in chunks_data if t in c["token_set"])
        for t in q_tokens
    }

    scored = []
    for idx, c in enumerate(chunks_data):
        score = 0.0
        txt_l = c["text_lower"]
        hdr_l = c["header_lower"]

        for t in q_tokens:
            df = doc_freq.get(t, 0)
            if df == 0:
                continue
            # 較長詞語（如英文詞或 2-3 字中文）比單字更有鑑別力
            length_boost = 1.6 if len(t) >= 2 else 0.6
            idf = (math.log((total_docs + 1) / (df + 0.5)) + 1.0) * length_boost
            tf = txt_l.count(t)
            if tf > 0:
                score += min(tf, 5) * idf
            if t in hdr_l:
                score += 2.5 * idf

        for ph in q_phrases:
            if ph in txt_l:
                score += 8.0
            if ph in hdr_l:
                score += 10.0

        if score > 0:
            scored.append((score, -idx, c))

    scored.sort(reverse=True)

    selected = []
    used_ids = set()

    # 1. 先為每份 PDF 保留最多 3 個最高分段落，確保多份 PDF 都有機會被睇到
    files_present = list(dict.fromkeys(c["file"] for c in chunks_data))
    per_file_seed = max(1, min(3, top_k // max(1, len(files_present) * 2)))
    for f in files_present:
        f_items = [item for item in scored if item[2]["file"] == f]
        for _, _, c in f_items[:per_file_seed]:
            cid = id(c)
            if cid not in used_ids and len(selected) < top_k:
                selected.append(c)
                used_ids.add(cid)

    # 2. 其餘名額直接按總分高低補齊，唔再硬卡每頁上限
    for _, _, c in scored:
        if len(selected) >= top_k:
            break
        cid = id(c)
        if cid not in used_ids:
            selected.append(c)
            used_ids.add(cid)

    # 3. 若完全冇高分命中，平均抽每份 PDF 頭幾段作參考
    if not selected:
        per_file = max(1, top_k // max(1, len(files_present)))
        file_counts: dict[str, int] = {}
        for c in chunks_data:
            f = c["file"]
            if file_counts.get(f, 0) < per_file:
                selected.append(c)
                file_counts[f] = file_counts.get(f, 0) + 1
                if len(selected) >= top_k:
                    break

    return selected


def format_chunks_context(chunks: list[dict]) -> str:
    if not chunks:
        return "（目前沒有載入任何 PDF 文件）"
    return "\n\n".join(
        f"[{c['file']} - 第 {c['page']} 頁]\n{c['text']}" for c in chunks
    )


def normalize_question(q: str) -> str:
    return re.sub(r"\s+", " ", q.strip().lower())


pdf_chunks, loaded_pdf_names, total_pdf_pages = load_pdf_chunks("pdfs")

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
        st.caption(f"共 {total_pdf_pages} 頁 / {len(pdf_chunks)} 個索引段落")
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
        if msg.get("sources"):
            with st.expander("🔍 查看今次檢索頁面"):
                for s in msg["sources"]:
                    st.caption(f"• {s}")

if prompt := st.chat_input("請輸入問題（例如：展會取消咁點？ / What is the height limit for Raw Space?）"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    cache_key = (verified_booth_key, normalize_question(prompt))

    with st.chat_message("assistant"):
        if cache_key in st.session_state.faq_cache:
            cached_item = st.session_state.faq_cache[cache_key]
            reply = cached_item["reply"]
            sources = cached_item.get("sources", [])
            if cached_item["escalated"]:
                st.session_state.tickets.append({
                    "booth": booth_no if booth_no else "未提供",
                    "question": prompt,
                })
            st.caption("⚡ 即時快取回覆")
            st.markdown(reply)
            if sources:
                with st.expander("🔍 查看今次檢索頁面"):
                    for s in sources:
                        st.caption(f"• {s}")
            st.session_state.messages.append({
                "role": "assistant",
                "content": reply,
                "sources": sources,
            })
        else:
            with st.spinner("檢索百頁手冊並分析中..."):
                selected_chunks = get_relevant_chunks(prompt, pdf_chunks, top_k=28)
                relevant_pdf_text = format_chunks_context(selected_chunks)
                sources = list(dict.fromkeys(
                    f"{c['file']} - 第 {c['page']} 頁" for c in selected_chunks
                ))

                system_instruction = f"""
你係專業嘅「展覽營運 AI 助手」。所有手冊及通告知識必須嚴格來自下方「相關 PDF 文件內容」，唔可以使用任何外部或預設手冊知識。請嚴格遵守以下規則：
1. 【語言一致】：自動偵測用戶提問語言（繁體中文、簡體中文、英文、日文等），並用完全相同語言回答。即使 PDF 係英文，只要用戶問中文，就必須用繁體中文清晰回答，並附上原文重點／條款編號作核對。
2. 【新舊資料覆蓋】：若多份 PDF 之間有衝突或補充（例如日期、條款更改），以較新或最新通告／更新文件為準，並指出來源檔案。
3. 【資料來源】：回答結尾必須用括號標註完全符合原文嘅 PDF 檔名及頁數，例如（來源：en.pdf 第 9 頁）。嚴禁估計或寫錯頁數。
4. 【嚴禁編造】：如果下方 PDF 片段及已核對攤位資料都冇明確相關資料，絕對唔可以自己作答或用一般常識頂替！請禮貌表示「現有 PDF 文件暫無相關資料，已為您記錄並轉交營運團隊跟進」，並在回覆最後一行加上標籤：[ESCALATE_TICKET]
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
                    "sources": sources,
                }

                st.markdown(reply)
                if sources:
                    with st.expander("🔍 查看今次檢索頁面"):
                        for s in sources:
                            st.caption(f"• {s}")
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": reply,
                    "sources": sources,
                })
