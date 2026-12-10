from pathlib import Path
import math
import re
import streamlit as st
from openai import OpenAI
from pypdf import PdfReader

st.set_page_config(page_title="Exhibitor Ops AI 助手 (MVP)", page_icon="🎪")
st.title("🎪 Exhibitor Ops AI 營運助手 (Demo)")
st.caption("支援中／英／多語言查詢 • 全量索引 PDF 手冊 • 智能分流反問 • 常見問題秒回")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "faq_cache" not in st.session_state:
    st.session_state.faq_cache = {}
if "pending_choice" not in st.session_state:
    # 儲存最近一輪出現 1. 2. 3. 選項時嘅原問題，方便用戶直接撳 1 / 2 / 3 追問
    st.session_state.pending_choice = None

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
    "進場": ["move-in", "build-up", "admission", "badge", "pass", "arrival", "hours"],
    "撤展": ["move-out", "dismantling", "teardown", "removal", "abandoned"],
    "證件": ["badge", "pass", "exhibitor pass", "contractor pass", "registration"],
    "保險": ["insurance", "liability", "indemnity", "public liability", "damage", "cover"],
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

    files_present = list(dict.fromkeys(c["file"] for c in chunks_data))
    per_file_seed = max(1, min(3, top_k // max(1, len(files_present) * 2)))
    for f in files_present:
        f_items = [item for item in scored if item[2]["file"] == f]
        for _, _, c in f_items[:per_file_seed]:
            cid = id(c)
            if cid not in used_ids and len(selected) < top_k:
                selected.append(c)
                used_ids.add(cid)

    for _, _, c in scored:
        if len(selected) >= top_k:
            break
        cid = id(c)
        if cid not in used_ids:
            selected.append(c)
            used_ids.add(cid)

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


def has_numbered_options(text: str) -> bool:
    return bool(re.search(r"(^|\n)\s*[123]\.", text))


def handle_user_query(user_query: str) -> None:
    # 如果上一輪 AI 問咗 1. 2. 3.，而今次用戶只覆「1」／「2」／「3」，自動併入原本問題去檢索同作答
    retrieval_query = user_query
    if user_query.strip() in {"1", "2", "3"} and st.session_state.pending_choice:
        retrieval_query = f"{st.session_state.pending_choice}（用戶選擇第 {user_query.strip()} 項）"

    st.session_state.messages.append({"role": "user", "content": user_query})
    with st.chat_message("user"):
        st.markdown(user_query)

    cache_key = normalize_question(retrieval_query)

    with st.chat_message("assistant"):
        if cache_key in st.session_state.faq_cache:
            cached_item = st.session_state.faq_cache[cache_key]
            reply = cached_item["reply"]
            sources = cached_item.get("sources", [])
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
            st.session_state.pending_choice = retrieval_query if has_numbered_options(reply) else None
            return

        with st.spinner("檢索 PDF 手冊並分析中..."):
            selected_chunks = get_relevant_chunks(retrieval_query, pdf_chunks, top_k=28)
            relevant_pdf_text = format_chunks_context(selected_chunks)
            sources = list(dict.fromkeys(
                f"{c['file']} - 第 {c['page']} 頁" for c in selected_chunks
            ))

            system_instruction = f"""
你係專業嘅「展覽營運 AI 助手」。所有手冊及通告知識必須嚴格來自下方「相關 PDF 文件內容」，唔可以使用任何外部或預設手冊知識。請嚴格遵守以下規則：
1. 【語言一致】：自動偵測用戶提問語言（繁體中文、簡體中文、英文、日文等），並用完全相同語言回答。即使 PDF 係英文，只要用戶問中文，就必須用繁體中文清晰回答，並附上原文重點／條款編號作核對。
2. 【新舊資料覆蓋】：若多份 PDF 之間有衝突或補充（例如日期、條款更改），以較新或最新通告／更新文件為準，並指出來源檔案。
3. 【資料來源】：回答結尾必須用括號標註完全符合原文嘅 PDF 檔名及頁數，例如（來源：en.pdf 第 9 頁）。嚴禁估計或寫錯頁數。
4. 【嚴禁編造】：如果下方 PDF 片段冇明確相關資料，直接禮貌表示「現有 PDF 文件暫無相關資料，請向主辦方或營運團隊查詢」，唔好作答，亦唔好要求用戶提供攤位號碼或核對碼（本系統只查閱公開手冊條款，不涉及個別攤位資料）。
5. 【分流反問】：當 PDF 內有多個明顯唔同嘅範疇、適用對象或情況（例如光地 vs 標攤、進場 vs 撤展、不同條款情況），而用戶提問較籠統或未指明邊一種時，請先簡要列出 `1.`、`2.`、`3.` 等選項，再禮貌反問用戶想了解邊一項（例如：「請問您想先了解邊一樣：\n1. ...\n2. ...\n3. ...」）。若用戶上一輪已揀數字（如 `1`、`2`、`3`）或某個選項，請直接針對該項詳細解答，唔好再重複問同一條分流問題。
6. 【免責提示】：如涉及截止日期、費用或安全規定，請簡短提醒「最終安排以主辦方最新書面通知為準」。

=== 相關 PDF 文件內容 ===
{relevant_pdf_text}
"""

            # 帶入最近幾輪對話，令用戶覆「1 / 2 / 3」時有上下文
            recent_history = st.session_state.messages[-7:-1]
            api_messages = [{"role": "system", "content": system_instruction}]
            for m in recent_history:
                if m["role"] in {"user", "assistant"}:
                    api_messages.append({"role": m["role"], "content": m["content"]})
            api_messages.append({"role": "user", "content": user_query})

            try:
                client = OpenAI(
                    base_url="https://openrouter.ai/api/v1",
                    api_key=st.secrets["OPENROUTER_API_KEY"],
                )
                completion = client.chat.completions.create(
                    model="openrouter/free",
                    messages=api_messages,
                )
                reply = (completion.choices[0].message.content or "").strip()
                if not reply:
                    reply = "模型暫時未有傳回內容，請再試一次或稍後查詢。"
            except Exception as e:
                reply = f"查詢時發生錯誤（{type(e).__name__}），請稍後再試。"

            if not reply.startswith(("模型暫時未有傳回內容", "查詢時發生錯誤")):
                st.session_state.faq_cache[cache_key] = {
                    "reply": reply,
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
            st.session_state.pending_choice = retrieval_query if has_numbered_options(reply) else None


pdf_chunks, loaded_pdf_names, total_pdf_pages = load_pdf_chunks("pdfs")

with st.sidebar:
    st.subheader("📄 已載入 PDF")
    if loaded_pdf_names:
        for name in loaded_pdf_names:
            st.caption(f"• {name}")
        st.caption(f"共 {total_pdf_pages} 頁 / {len(pdf_chunks)} 個索引段落")
    else:
        st.caption("暫無 PDF（請放檔案入 GitHub `pdfs/` 資料夾）")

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

# 如果上一輪 AI 列咗 1. 2. 3. 選項，顯示快捷按鈕方便一撳即答
if st.session_state.pending_choice:
    st.caption("快速選擇上一輪列出嘅選項：")
    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("選 1", use_container_width=True):
            handle_user_query("1")
            st.rerun()
    with c2:
        if st.button("選 2", use_container_width=True):
            handle_user_query("2")
            st.rerun()
    with c3:
        if st.button("選 3", use_container_width=True):
            handle_user_query("3")
            st.rerun()

if prompt := st.chat_input("請輸入問題（例如：進場有咩要注意？ / 保險要買咩？）"):
    handle_user_query(prompt)
    st.rerun()
