# -*- coding: utf-8 -*-
"""
旅遊規劃工具 (Travel Planner)
=================================
一個以 Streamlit 打造的雙頁面旅遊規劃工具：
  1. 自選旅遊景點：新增／編輯／刪除景點，並自動產生 Google Maps 連結
  2. 行程規劃：挑選景點、拖拉排序、自動計算時間表、智慧景點推薦

部署：GitHub + Streamlit Community Cloud
作者：Claude
"""

import os
import uuid
import urllib.parse
from datetime import datetime, timedelta, time as dtime

import requests
import streamlit as st

# ------------------------------------------------------------------
# 選用套件：streamlit-sortables（拖拉排序元件）
# 若環境中尚未安裝，改用「上移／下移」按鈕作為替代方案，
# 讓程式在任何環境下都能正常執行。
# ------------------------------------------------------------------
try:
    from streamlit_sortables import sort_items
    SORTABLE_AVAILABLE = True
except ImportError:
    SORTABLE_AVAILABLE = False


# ====================================================================
# 常數設定
# ====================================================================
TAIWAN_CITIES = [
    "台北市", "新北市", "桃園市", "台中市", "台南市", "高雄市",
    "基隆市", "新竹市", "新竹縣", "苗栗縣", "彰化縣", "南投縣",
    "雲林縣", "嘉義市", "嘉義縣", "屏東縣", "宜蘭縣", "花蓮縣",
    "台東縣", "澎湖縣", "金門縣", "連江縣",
]

DEFAULT_DURATION_MIN = 60          # 預設每個景點停留時間（分鐘）
DEFAULT_TRAVEL_MIN = 15            # 尚未串接交通時間 API 時的預設交通時間（分鐘）


# ====================================================================
# Google Maps API 相關輔助函式
# ====================================================================
def get_google_maps_api_key() -> str:
    """
    取得 Google Maps API 金鑰。
    優先順序：st.secrets["GOOGLE_MAPS_API_KEY"] > 環境變數 GOOGLE_MAPS_API_KEY

    部署到 Streamlit Community Cloud 時，請在
    App → Settings → Secrets 中加入：
        GOOGLE_MAPS_API_KEY = "你的金鑰"
    """
    try:
        if "GOOGLE_MAPS_API_KEY" in st.secrets:
            return st.secrets["GOOGLE_MAPS_API_KEY"]
    except Exception:
        # 本地端沒有 secrets.toml 時 st.secrets 會丟例外，屬正常情況
        pass
    return os.environ.get("GOOGLE_MAPS_API_KEY", "")


def generate_maps_search_link(query: str) -> str:
    """產生 Google Maps 搜尋連結（不需要 API Key 的備用機制）"""
    encoded = urllib.parse.quote(query)
    return f"https://www.google.com/maps/search/?api=1&query={encoded}"


def geocode_place(place_name: str, city: str, api_key: str) -> dict:
    """
    呼叫 Google Geocoding API 取得景點地址與座標。
    若沒有 API Key 或呼叫失敗，回傳備用結果（僅含搜尋連結）。

    回傳格式：
        {
            "address": str,           # 正式地址（無 API 時為空字串）
            "lat": float | None,
            "lng": float | None,
            "maps_link": str,         # 一定會有值
            "source": "api" | "fallback"
        }
    """
    query = f"{city}{place_name}"
    fallback_result = {
        "address": "",
        "lat": None,
        "lng": None,
        "maps_link": generate_maps_search_link(query),
        "source": "fallback",
    }

    if not api_key:
        return fallback_result

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"address": query, "key": api_key, "language": "zh-TW"},
            timeout=5,
        )
        data = resp.json()
        if data.get("status") == "OK" and data.get("results"):
            result = data["results"][0]
            location = result["geometry"]["location"]
            return {
                "address": result.get("formatted_address", ""),
                "lat": location.get("lat"),
                "lng": location.get("lng"),
                "maps_link": generate_maps_search_link(query),
                "source": "api",
            }
    except requests.RequestException:
        pass

    return fallback_result


def calculate_travel_time_minutes(origin: dict, destination: dict, api_key: str) -> int:
    """
    【擴充預留】呼叫 Google Maps Distance Matrix API 計算兩景點間交通時間。

    origin / destination 應為景點 dict，包含 lat / lng（若有）或 name。
    目前若沒有 API Key、或座標資訊不足，回傳預設交通時間 DEFAULT_TRAVEL_MIN，
    僅實作介面骨架，方便未來接上真實 API。
    """
    if not api_key or not origin.get("lat") or not destination.get("lat"):
        return DEFAULT_TRAVEL_MIN

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/distancematrix/json",
            params={
                "origins": f"{origin['lat']},{origin['lng']}",
                "destinations": f"{destination['lat']},{destination['lng']}",
                "key": api_key,
                "language": "zh-TW",
            },
            timeout=5,
        )
        data = resp.json()
        element = data["rows"][0]["elements"][0]
        if element.get("status") == "OK":
            return round(element["duration"]["value"] / 60)
    except (requests.RequestException, KeyError, IndexError):
        pass

    return DEFAULT_TRAVEL_MIN


# ====================================================================
# Session State 初始化
# ====================================================================
def init_session_state():
    """集中初始化所有跨頁面共用的 session_state 變數"""
    if "attractions" not in st.session_state:
        # 每個景點: {id, city, name, note, address, maps_link, lat, lng}
        st.session_state.attractions = []

    if "itinerary" not in st.session_state:
        # 行程中的景點 id，依序排列
        st.session_state.itinerary = []

    if "durations" not in st.session_state:
        # {attraction_id: 停留分鐘數}
        st.session_state.durations = {}

    if "start_time" not in st.session_state:
        st.session_state.start_time = dtime(9, 0)

    if "editing_id" not in st.session_state:
        st.session_state.editing_id = None


def get_attraction_by_id(attraction_id: str) -> dict:
    for a in st.session_state.attractions:
        if a["id"] == attraction_id:
            return a
    return None


def delete_attraction(attraction_id: str):
    """刪除景點，並同步從行程中移除"""
    st.session_state.attractions = [
        a for a in st.session_state.attractions if a["id"] != attraction_id
    ]
    st.session_state.itinerary = [
        i for i in st.session_state.itinerary if i != attraction_id
    ]
    st.session_state.durations.pop(attraction_id, None)


# ====================================================================
# 第一頁：自選旅遊景點
# ====================================================================
def page_attractions():
    st.header("📍 自選旅遊景點")
    st.caption("新增你想去的景點，系統會自動產生 Google Maps 連結。")

    api_key = get_google_maps_api_key()
    if not api_key:
        st.info(
            "尚未設定 Google Maps API 金鑰，將以「Google Maps 搜尋連結」取代自動地址查詢。"
            "如需啟用完整地址查詢，請在 Streamlit Secrets 或環境變數中設定 "
            "`GOOGLE_MAPS_API_KEY`。",
            icon="ℹ️",
        )

    # ---------------- 新增景點表單 ----------------
    with st.expander("➕ 新增景點", expanded=True):
        with st.form("add_attraction_form", clear_on_submit=True):
            col1, col2 = st.columns(2)
            with col1:
                city = st.selectbox("縣市", TAIWAN_CITIES)
            with col2:
                name = st.text_input("景點名稱", placeholder="例如：九份老街")
            note = st.text_area(
                "備註",
                placeholder="門票費用、營業時間、注意事項等...",
                height=80,
            )
            submitted = st.form_submit_button("新增景點", use_container_width=True)

            if submitted:
                if not name.strip():
                    st.warning("請輸入景點名稱")
                else:
                    geo = geocode_place(name.strip(), city, api_key)
                    new_attraction = {
                        "id": str(uuid.uuid4()),
                        "city": city,
                        "name": name.strip(),
                        "note": note.strip(),
                        "address": geo["address"],
                        "maps_link": geo["maps_link"],
                        "lat": geo["lat"],
                        "lng": geo["lng"],
                    }
                    st.session_state.attractions.append(new_attraction)
                    st.success(f"已新增「{name}」")
                    st.rerun()

    st.divider()

    # ---------------- 景點清單（依縣市分組） ----------------
    st.subheader("📋 景點清單")

    if not st.session_state.attractions:
        st.write("目前尚未新增任何景點，請使用上方表單新增。")
        return

    # 依縣市分組
    grouped = {}
    for a in st.session_state.attractions:
        grouped.setdefault(a["city"], []).append(a)

    for city in TAIWAN_CITIES:
        if city not in grouped:
            continue
        with st.expander(f"🏙️ {city}（{len(grouped[city])} 個景點）", expanded=False):
            for attraction in grouped[city]:
                render_attraction_row(attraction, api_key)


def render_attraction_row(attraction: dict, api_key: str):
    """顯示單一景點列，包含編輯 / 刪除按鈕"""
    is_editing = st.session_state.editing_id == attraction["id"]

    if is_editing:
        # ---------------- 編輯模式 ----------------
        with st.form(f"edit_form_{attraction['id']}"):
            new_city = st.selectbox(
                "縣市", TAIWAN_CITIES,
                index=TAIWAN_CITIES.index(attraction["city"]),
                key=f"edit_city_{attraction['id']}",
            )
            new_name = st.text_input(
                "景點名稱", value=attraction["name"], key=f"edit_name_{attraction['id']}"
            )
            new_note = st.text_area(
                "備註", value=attraction["note"], key=f"edit_note_{attraction['id']}"
            )
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("💾 儲存", use_container_width=True)
            cancel = c2.form_submit_button("取消", use_container_width=True)

            if save:
                # 若名稱或縣市有變動，重新產生地址／連結
                if new_name.strip() != attraction["name"] or new_city != attraction["city"]:
                    geo = geocode_place(new_name.strip(), new_city, api_key)
                    attraction["address"] = geo["address"]
                    attraction["maps_link"] = geo["maps_link"]
                    attraction["lat"] = geo["lat"]
                    attraction["lng"] = geo["lng"]
                attraction["city"] = new_city
                attraction["name"] = new_name.strip()
                attraction["note"] = new_note.strip()
                st.session_state.editing_id = None
                st.rerun()

            if cancel:
                st.session_state.editing_id = None
                st.rerun()
        return

    # ---------------- 一般顯示模式 ----------------
    col_info, col_edit, col_del = st.columns([6, 1, 1])
    with col_info:
        st.markdown(f"**{attraction['name']}**")
        if attraction["address"]:
            st.caption(f"📮 {attraction['address']}")
        st.markdown(f"[🗺️ 在 Google Maps 開啟]({attraction['maps_link']})")
        if attraction["note"]:
            st.caption(f"📝 {attraction['note']}")
    with col_edit:
        if st.button("編輯", key=f"edit_btn_{attraction['id']}"):
            st.session_state.editing_id = attraction["id"]
            st.rerun()
    with col_del:
        if st.button("刪除", key=f"del_btn_{attraction['id']}"):
            delete_attraction(attraction["id"])
            st.rerun()
    st.markdown("---")


# ====================================================================
# 第二頁：行程規劃
# ====================================================================
def page_itinerary():
    st.header("🗓️ 行程規劃")

    if not st.session_state.attractions:
        st.warning("請先到「自選旅遊景點」頁面新增景點，才能規劃行程。")
        return

    api_key = get_google_maps_api_key()

    # ---------------- 新增景點到行程 ----------------
    st.subheader("加入景點")
    attraction_map = {a["id"]: a for a in st.session_state.attractions}
    available = [
        a for a in st.session_state.attractions if a["id"] not in st.session_state.itinerary
    ]

    if available:
        col1, col2 = st.columns([4, 1])
        with col1:
            options = {f"[{a['city']}] {a['name']}": a["id"] for a in available}
            chosen_label = st.selectbox("選擇要加入行程的景點", list(options.keys()))
        with col2:
            st.write("")
            st.write("")
            if st.button("加入行程", use_container_width=True):
                add_to_itinerary(options[chosen_label])
                st.rerun()
    else:
        st.caption("所有景點都已加入行程。")

    st.divider()

    # ---------------- 拖拉排序 ----------------
    st.subheader("行程順序")

    if not st.session_state.itinerary:
        st.write("目前行程是空的，請從上方選擇景點加入。")
    else:
        render_itinerary_sorter()

    st.divider()

    # ---------------- 停留時間設定 ----------------
    if st.session_state.itinerary:
        st.subheader("⏱️ 各景點停留時間（分鐘）")
        cols = st.columns(min(4, len(st.session_state.itinerary)))
        for idx, attraction_id in enumerate(st.session_state.itinerary):
            attraction = attraction_map.get(attraction_id)
            if not attraction:
                continue
            with cols[idx % len(cols)]:
                current = st.session_state.durations.get(attraction_id, DEFAULT_DURATION_MIN)
                new_val = st.number_input(
                    attraction["name"],
                    min_value=5,
                    max_value=600,
                    step=5,
                    value=current,
                    key=f"duration_{attraction_id}",
                )
                st.session_state.durations[attraction_id] = new_val

        st.divider()

        # ---------------- 起始時間 & 自動計算時間表 ----------------
        st.subheader("🕒 行程時間表")
        st.session_state.start_time = st.time_input(
            "出發時間", value=st.session_state.start_time
        )
        render_schedule_table(api_key)

    st.divider()

    # ---------------- 智慧景點推薦 ----------------
    render_recommendations()


def add_to_itinerary(attraction_id: str):
    st.session_state.itinerary.append(attraction_id)
    st.session_state.durations.setdefault(attraction_id, DEFAULT_DURATION_MIN)


def render_itinerary_sorter():
    """
    使用 streamlit-sortables 提供拖拉排序；
    若套件未安裝，則以「上移／下移」按鈕作為替代方案。
    """
    attraction_map = {a["id"]: a for a in st.session_state.attractions}
    id_to_label = {
        aid: f"[{attraction_map[aid]['city']}] {attraction_map[aid]['name']}"
        for aid in st.session_state.itinerary
        if aid in attraction_map
    }
    label_to_id = {v: k for k, v in id_to_label.items()}
    current_labels = [id_to_label[aid] for aid in st.session_state.itinerary if aid in id_to_label]

    if SORTABLE_AVAILABLE:
        st.caption("拖曳下方項目即可調整順序：")
        sorted_labels = sort_items(current_labels, key="itinerary_sortable")
        new_order = [label_to_id[label] for label in sorted_labels]
        if new_order != st.session_state.itinerary:
            st.session_state.itinerary = new_order
            st.rerun()
    else:
        st.caption("（未偵測到 streamlit-sortables 套件，改用上移／下移按鈕排序）")
        for idx, attraction_id in enumerate(list(st.session_state.itinerary)):
            attraction = attraction_map.get(attraction_id)
            if not attraction:
                continue
            c1, c2, c3, c4 = st.columns([5, 1, 1, 1])
            c1.write(f"{idx + 1}. [{attraction['city']}] {attraction['name']}")
            if c2.button("⬆️", key=f"up_{attraction_id}") and idx > 0:
                swap_itinerary(idx, idx - 1)
                st.rerun()
            if c3.button("⬇️", key=f"down_{attraction_id}") and idx < len(st.session_state.itinerary) - 1:
                swap_itinerary(idx, idx + 1)
                st.rerun()
            if c4.button("移除", key=f"remove_{attraction_id}"):
                st.session_state.itinerary.remove(attraction_id)
                st.rerun()


def swap_itinerary(i: int, j: int):
    lst = st.session_state.itinerary
    lst[i], lst[j] = lst[j], lst[i]


def render_schedule_table(api_key: str):
    """依起始時間、停留時間、（預留）交通時間，自動計算每個景點的抵達／離開時間"""
    attraction_map = {a["id"]: a for a in st.session_state.attractions}
    current_dt = datetime.combine(datetime.today(), st.session_state.start_time)

    rows = []
    prev_attraction = None
    for attraction_id in st.session_state.itinerary:
        attraction = attraction_map.get(attraction_id)
        if not attraction:
            continue

        # 交通時間（第一站沒有交通時間；之後呼叫預留介面函式）
        if prev_attraction is not None:
            travel_min = calculate_travel_time_minutes(prev_attraction, attraction, api_key)
            current_dt += timedelta(minutes=travel_min)
        else:
            travel_min = 0

        arrival = current_dt
        duration = st.session_state.durations.get(attraction_id, DEFAULT_DURATION_MIN)
        departure = arrival + timedelta(minutes=duration)

        rows.append({
            "景點": f"[{attraction['city']}] {attraction['name']}",
            "交通時間(分)": travel_min,
            "抵達時間": arrival.strftime("%H:%M"),
            "離開時間": departure.strftime("%H:%M"),
            "停留(分)": duration,
        })

        current_dt = departure
        prev_attraction = attraction

    st.table(rows)
    st.caption(
        "交通時間目前為預設值／示意值，如需精確計算，請設定 Google Maps API 金鑰 "
        "以啟用 Distance Matrix API（見 `calculate_travel_time_minutes` 函式）。"
    )


def render_recommendations():
    """根據目前行程中景點的縣市，推薦同縣市內尚未加入行程的其他景點"""
    st.subheader("💡 智慧景點推薦")

    attraction_map = {a["id"]: a for a in st.session_state.attractions}
    itinerary_cities = {
        attraction_map[aid]["city"]
        for aid in st.session_state.itinerary
        if aid in attraction_map
    }

    if not itinerary_cities:
        st.caption("將景點加入行程後，這裡會依縣市推薦其他相關景點。")
        return

    recommendations = [
        a for a in st.session_state.attractions
        if a["city"] in itinerary_cities and a["id"] not in st.session_state.itinerary
    ]

    if not recommendations:
        st.caption("目前所選縣市中的景點都已加入行程，沒有更多推薦。")
        return

    st.caption(f"根據行程中的縣市（{', '.join(itinerary_cities)}）為你推薦：")
    for rec in recommendations:
        c1, c2 = st.columns([5, 1])
        with c1:
            st.write(f"📌 [{rec['city']}] {rec['name']}")
            if rec["note"]:
                st.caption(rec["note"])
        with c2:
            if st.button("加到行程", key=f"rec_add_{rec['id']}"):
                add_to_itinerary(rec["id"])
                st.rerun()


# ====================================================================
# 主程式進入點
# ====================================================================
def main():
    st.set_page_config(
        page_title="旅遊規劃工具",
        page_icon="🧳",
        layout="wide",
    )
    init_session_state()

    st.sidebar.title("🧳 旅遊規劃工具")
    page = st.sidebar.radio(
        "選擇頁面",
        ["📍 自選旅遊景點", "🗓️ 行程規劃"],
    )
    st.sidebar.divider()
    st.sidebar.caption(f"已建立景點：{len(st.session_state.attractions)} 個")
    st.sidebar.caption(f"行程中景點：{len(st.session_state.itinerary)} 個")

    if page == "📍 自選旅遊景點":
        page_attractions()
    else:
        page_itinerary()


if __name__ == "__main__":
    main()
