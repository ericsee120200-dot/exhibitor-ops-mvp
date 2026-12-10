import streamlit as st
from openai import OpenAI
from manual_data import BASE_MANUAL, LATEST_UPDATES, EXHIBITOR_STATUS

st.set_page_config(page_title="Exhibitor Ops AI 助手 (MVP)", page_icon="🎪")
st.title("🎪 Exhibitor Ops AI 營運助手 (Demo)")
st.caption("支援中／英／多語言查詢 • 最新通告自動覆蓋舊手冊 • 未知問題轉人工跟進")

if "tickets" not in st.session_state:
    st.session_state.tickets = []
if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    st.header("🔑 攤位身份核對（選填）")
    booth_no = st.text_input("攤位號碼 (如 A101 / B205)").strip().upper()
    verify_code = st.text_input("4位數核對碼 (如 8821 / 3940)", type="password").strip()

    verified_info = "未提供或核對未通過（不可透露任何個別攤位狀態）"
    if booth_no in EXHIBITOR_STATUS and EXHIBITOR_STATUS[booth_no]["code"] == verify_code:
        info = EXHIBITOR_STATUS[booth_no]
        verified_info = f"已核對攤位 {booth_no}（{info['company']}，類別：{info['tier']}）：{info['status']}"
        st.success(f"已驗證：{booth_no}")
    elif booth_no:
        st.warning("攤位號或核對碼不正確，僅提供公開手冊查詢。")

    st.divider()
    st.subheader(f"📋 待跟進工單 ({len(st.session_state.tickets)})")
    for t in st.session_state.tickets:
        st.info(f"**攤位：{t['booth']}**\n問題：{t['question']}")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("請輸入問題（例如：光地幾時截交圖則？ / What is included in Shell Scheme?）"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    system_instruction = f"""
你係專業嘅「展覽營運 AI 助手」。請嚴格遵守以下規則：
1. 【語言一致】：自動偵測用戶提問語言（繁體中文、簡體中文、英文、日文等），並用完全相同語言回答。
2. 【新舊資料覆蓋】：若《最新營運通告》與《基礎展商手冊》有衝突（例如日期或時間更改），必須以《最新營運通告》為準，並明確指出已按最新通告更新。
3. 【資料來源】：回答結尾必須用括號標註參考來源，例如（來源：最新營運通告 2027-03-28）或（來源：展商手冊）。
4. 【嚴禁編造】：如果手冊、通告及已核對攤位資料都冇答案，絕對唔可以自己作答案！請禮貌表示「手冊暫無相關資料，已為您記錄並轉交營運團隊跟進」，並在回覆最後一行加上標籤：[ESCALATE_TICKET]
5. 【私隱保護】：只有當下方顯示「已核對攤位」時，先可以回答該攤位嘅個別進度；否則一律要求用戶喺左邊輸入正確攤位號同核對碼。
6. 【免責提示】：如涉及截止日期、費用或安全規定，請簡短提醒「最終安排以主辦方最新書面通知為準」。

=== 基礎展商手冊 ===
{BASE_MANUAL}

=== 最新營運通告（最高優先權） ===
{LATEST_UPDATES}

=== 當前用戶攤位核對狀態 ===
{verified_info}
"""

    with st.chat_message("assistant"):
        with st.spinner("查詢手冊與最新通告中..."):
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
            reply = completion.choices[0].message.content

            if "[ESCALATE_TICKET]" in reply:
                reply = reply.replace("[ESCALATE_TICKET]", "").strip()
                st.session_state.tickets.append({
                    "booth": booth_no if booth_no else "未提供",
                    "question": prompt
                })

            st.markdown(reply)
            st.session_state.messages.append({"role": "assistant", "content": reply})