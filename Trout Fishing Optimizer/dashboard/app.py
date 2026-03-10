"""
California Trout Fishing Optimizer — Streamlit Dashboard
"""

import sys
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from db.loader import get_engine

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="CA Trout Fishing Optimizer",
    page_icon="🎣",
    layout="wide",
)

SCORE_COLOR_SCALE = [
    [0.0,  "#d73027"],
    [0.25, "#fc8d59"],
    [0.5,  "#fee090"],
    [0.75, "#91bfdb"],
    [1.0,  "#4575b4"],
]

# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600)
def load_data() -> pd.DataFrame:
    engine = get_engine()
    df = pd.read_sql("SELECT * FROM fishing_scores", engine)
    df["date"] = pd.to_datetime(df["date"])
    df["temp_avg_c"] = (df["temperature_2m_max"] + df["temperature_2m_min"]) / 2
    df["temp_avg_f"] = df["temp_avg_c"] * 9 / 5 + 32
    df["temp_max_f"] = df["temperature_2m_max"] * 9 / 5 + 32
    df["temp_min_f"] = df["temperature_2m_min"] * 9 / 5 + 32
    return df


df = load_data()
forecast_df = df[df["period"] == "forecast"].copy()
past_df = df[df["period"] == "past"].copy()

# ---------------------------------------------------------------------------
# Sidebar filters
# ---------------------------------------------------------------------------

st.sidebar.title("🎣 Filters")

counties = sorted(df["county"].dropna().unique())
selected_counties = st.sidebar.multiselect(
    "County", counties, default=counties, help="Filter by county"
)

date_min = forecast_df["date"].min().date()
date_max = forecast_df["date"].max().date()
selected_dates = st.sidebar.date_input(
    "Forecast date range",
    value=(date_min, date_max),
    min_value=date_min,
    max_value=date_max,
)

min_score = st.sidebar.slider("Minimum score", 0, 100, 40)

st.sidebar.markdown("---")
st.sidebar.markdown("**Score weights**")
st.sidebar.caption(
    "Stocking recency 35% · Temperature 30% · Pressure 20% · Cloud cover 15%"
)

# Apply filters
start_date, end_date = (
    (selected_dates[0], selected_dates[1])
    if len(selected_dates) == 2
    else (date_min, date_max)
)

filtered = forecast_df[
    (forecast_df["county"].isin(selected_counties)) &
    (forecast_df["date"].dt.date >= start_date) &
    (forecast_df["date"].dt.date <= end_date) &
    (forecast_df["score_total"] >= min_score)
].copy()

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.title("🎣 California Trout Fishing Optimizer")
st.caption(
    f"Scoring {forecast_df['water_name'].nunique()} locations across "
    f"{forecast_df['county'].nunique()} counties · "
    f"Forecast: {date_min} to {date_max}"
)

# ---------------------------------------------------------------------------
# KPI row
# ---------------------------------------------------------------------------

col1, col2, col3, col4 = st.columns(4)

top_spot = filtered.loc[filtered["score_total"].idxmax()] if not filtered.empty else None

col1.metric(
    "Top spot score",
    f"{top_spot['score_total']:.0f}/100" if top_spot is not None else "—",
    help="Highest scoring location in current filters",
)
col2.metric(
    "Top location",
    top_spot["water_name"] if top_spot is not None else "—",
    top_spot["county"] if top_spot is not None else "",
)
col3.metric(
    "Locations above threshold",
    f"{filtered['water_name'].nunique()}",
    f"of {forecast_df['water_name'].nunique()} total",
)
col4.metric(
    "Best date",
    str(filtered.loc[filtered["score_total"].idxmax(), "date"].date())
    if not filtered.empty else "—",
)

st.markdown("---")

# ---------------------------------------------------------------------------
# Tab layout
# ---------------------------------------------------------------------------

tab1, tab2, tab3, tab4 = st.tabs(
    ["📋 Rankings", "🗺️ Map", "📈 Trends", "🔍 Location Detail"]
)

# ── Tab 1: Rankings ──────────────────────────────────────────────────────────
with tab1:
    st.subheader("Top Fishing Spots — Next 7 Days")

    top_n = (
        filtered
        .sort_values("score_total", ascending=False)
        .drop_duplicates(subset=["water_name", "county"])
        .head(25)
        .reset_index(drop=True)
    )

    if top_n.empty:
        st.info("No locations match your current filters.")
    else:
        # Score bar chart
        fig = px.bar(
            top_n,
            x="score_total",
            y="water_name",
            orientation="h",
            color="score_total",
            color_continuous_scale=SCORE_COLOR_SCALE,
            range_color=[0, 100],
            labels={"score_total": "Score", "water_name": ""},
            hover_data=["county", "date", "pressure_trend", "days_since_stocked"],
        )
        fig.update_layout(
            height=500,
            yaxis={"categoryorder": "total ascending"},
            coloraxis_showscale=False,
            margin=dict(l=10, r=10, t=10, b=10),
        )
        st.plotly_chart(fig, use_container_width=True)

        # Detail table
        display_cols = {
            "water_name": "Location",
            "county": "County",
            "date": "Best Date",
            "score_total": "Score",
            "days_since_stocked": "Days Since Stocked",
            "temp_avg_f": "Avg Temp (°F)",
            "pressure_trend": "Pressure",
            "cloud_cover_mean": "Cloud %",
            "precipitation_sum": "Rain (mm)",
        }
        table = top_n[[c for c in display_cols if c in top_n.columns]].rename(columns=display_cols)
        table["Avg Temp (°F)"] = table["Avg Temp (°F)"].round(1)
        table["Score"] = table["Score"].astype(int)
        st.dataframe(table, use_container_width=True, hide_index=True)

# ── Tab 2: Map ───────────────────────────────────────────────────────────────
with tab2:
    st.subheader("Score Map — Best Day Per Location")

    map_df = (
        filtered
        .sort_values("score_total", ascending=False)
        .drop_duplicates(subset=["water_name", "county"])
    )

    if map_df.empty:
        st.info("No locations match your current filters.")
    else:
        fig_map = px.scatter_mapbox(
            map_df,
            lat="lat",
            lon="lon",
            color="score_total",
            size="score_total",
            size_max=20,
            color_continuous_scale=SCORE_COLOR_SCALE,
            range_color=[0, 100],
            hover_name="water_name",
            hover_data={
                "county": True,
                "score_total": True,
                "days_since_stocked": True,
                "pressure_trend": True,
                "lat": False,
                "lon": False,
            },
            mapbox_style="carto-positron",
            zoom=5.5,
            center={"lat": 37.5, "lon": -119.5},
            labels={"score_total": "Score"},
        )
        fig_map.update_layout(
            height=580,
            margin=dict(l=0, r=0, t=0, b=0),
            coloraxis_colorbar=dict(title="Score"),
        )
        st.plotly_chart(fig_map, use_container_width=True)

# ── Tab 3: Trends ─────────────────────────────────────────────────────────────
with tab3:
    st.subheader("Score Over Time — Top Locations")

    top_locations = (
        filtered
        .groupby("water_name")["score_total"]
        .mean()
        .nlargest(8)
        .index.tolist()
    )

    trend_df = forecast_df[
        (forecast_df["water_name"].isin(top_locations)) &
        (forecast_df["county"].isin(selected_counties))
    ]

    if trend_df.empty:
        st.info("No data for selected filters.")
    else:
        fig_trend = px.line(
            trend_df,
            x="date",
            y="score_total",
            color="water_name",
            markers=True,
            labels={"score_total": "Score", "date": "Date", "water_name": "Location"},
        )
        fig_trend.update_layout(
            height=400,
            yaxis_range=[0, 105],
            hovermode="x unified",
            margin=dict(l=10, r=10, t=10, b=10),
        )
        st.plotly_chart(fig_trend, use_container_width=True)

    # Factor breakdown heatmap for top locations
    st.subheader("Factor Score Breakdown")
    factor_cols = ["score_stocking", "score_temperature", "score_pressure", "score_cloud"]
    factor_labels = ["Stocking", "Temperature", "Pressure", "Cloud Cover"]

    factor_df = (
        forecast_df[forecast_df["water_name"].isin(top_locations)]
        .groupby("water_name")[factor_cols]
        .mean()
        .round(2)
    )
    factor_df.columns = factor_labels

    fig_heat = px.imshow(
        factor_df,
        color_continuous_scale="RdYlGn",
        zmin=0, zmax=1,
        text_auto=True,
        aspect="auto",
        labels={"color": "Score (0-1)"},
    )
    fig_heat.update_layout(
        height=350,
        margin=dict(l=10, r=10, t=10, b=10),
    )
    st.plotly_chart(fig_heat, use_container_width=True)

# ── Tab 4: Location Detail ────────────────────────────────────────────────────
with tab4:
    st.subheader("Location Detail")

    all_locations = sorted(df["water_name"].dropna().unique())
    selected_loc = st.selectbox("Select a location", all_locations)

    today = pd.Timestamp.now().normalize()
    loc_df = df[df["water_name"] == selected_loc].sort_values("date")
    loc_forecast = loc_df[(loc_df["period"] == "forecast") & (loc_df["date"] >= today)]
    loc_past = loc_df[(loc_df["period"] == "past") | (loc_df["date"] < today)]
    # Append the first forecast point to past so the two lines connect
    if not loc_forecast.empty:
        loc_past = pd.concat([loc_past, loc_forecast.iloc[[0]]], ignore_index=True)

    if loc_df.empty:
        st.info("No data for this location.")
    else:
        lcol1, lcol2, lcol3 = st.columns(3)
        lcol1.metric("County", loc_df["county"].iloc[0])
        lcol2.metric(
            "Best forecast score",
            f"{loc_forecast['score_total'].max():.0f}/100"
            if not loc_forecast.empty else "—"
        )
        lcol3.metric(
            "Days since last stocked",
            f"{loc_forecast['days_since_stocked'].min():.0f}"
            if not loc_forecast.empty and loc_forecast["days_since_stocked"].notna().any()
            else "Unknown"
        )

        # Score over full date range (past + forecast)
        fig_loc = go.Figure()
        fig_loc.add_trace(go.Scatter(
            x=loc_past["date"], y=loc_past["score_total"],
            name="Past", line=dict(color="#aaaaaa", dash="dot"), mode="lines+markers"
        ))
        fig_loc.add_trace(go.Scatter(
            x=loc_forecast["date"], y=loc_forecast["score_total"],
            name="Forecast", line=dict(color="#4575b4", width=2), mode="lines+markers"
        ))
        # Stocking event markers
        stocked = loc_df[loc_df["week_of_plant"].notna() & (loc_df["days_since_stocked"] == 0)]
        if not stocked.empty:
            fig_loc.add_trace(go.Scatter(
                x=stocked["date"], y=stocked["score_total"],
                name="Stocking event", mode="markers",
                marker=dict(symbol="star", size=14, color="#e6550d"),
            ))
        today_str = pd.Timestamp.now().strftime("%Y-%m-%d")
        fig_loc.add_trace(go.Scatter(
            x=[today_str, today_str],
            y=[0, 105],
            mode="lines",
            line=dict(dash="dash", color="gray", width=1),
            name="Today",
            showlegend=True,
        ))
        fig_loc.update_layout(
            title=f"{selected_loc} — Score History & Forecast",
            yaxis_range=[0, 105],
            height=380,
            hovermode="x unified",
            margin=dict(l=10, r=10, t=40, b=10),
        )
        st.plotly_chart(fig_loc, use_container_width=True)

        # Weather detail table
        st.markdown("**Forecast conditions**")
        if not loc_forecast.empty:
            wx_cols = {
                "date": "Date", "score_total": "Score",
                "temp_max_f": "High (°F)", "temp_min_f": "Low (°F)",
                "precipitation_sum": "Rain (mm)", "wind_speed_10m_max": "Wind (km/h)",
                "cloud_cover_mean": "Cloud %", "pressure_trend": "Pressure",
            }
            wx_table = loc_forecast[[c for c in wx_cols if c in loc_forecast.columns]].rename(columns=wx_cols)
            for col in ["High (°F)", "Low (°F)"]:
                if col in wx_table:
                    wx_table[col] = wx_table[col].round(1)
            wx_table["Score"] = wx_table["Score"].astype(int)
            st.dataframe(wx_table, use_container_width=True, hide_index=True)
