import streamlit as st
import pandas as pd
from sqlalchemy.orm import Session

from mlb_stats_lab.db.session import SessionLocal
from mlb_stats_lab.db.models import Player
from mlb_stats_lab.analytics.bvp import get_bvp_matchup
from mlb_stats_lab.analytics.rolling import get_player_recent_form, get_pitcher_recent_form
from mlb_stats_lab.analytics.splits import get_batter_platoon_splits

st.set_page_config(page_title="MLB Stats Lab", layout="wide")
st.title("⚾ MLB Stats Lab Dashboard")

def get_player(db: Session, name: str):
    return db.query(Player).filter(Player.full_name.ilike(f"%{name}%")).first()

# Global Season Selector in the sidebar
st.sidebar.header("Global Settings")
season = st.sidebar.number_input("Season", value=2026, step=1)

# Create 3 distinct tabs
tab1, tab2, tab3 = st.tabs(["⚔️ Matchup Predictor", "🏏 Batter Profile", "🎯 Pitcher Profile"])

db = SessionLocal()
try:
    # --- TAB 1: MATCHUP PREDICTOR ---
    with tab1:
        st.header("Head-to-Head Matchup")
        col1, col2 = st.columns(2)
        with col1:
            m_batter_name = st.text_input("Batter Name", value="Shohei Ohtani", key="m_bat")
        with col2:
            m_pitcher_name = st.text_input("Pitcher Name", value="Payton Tolle", key="m_pit")

        if st.button("Analyze Matchup", key="btn_matchup"):
            m_batter = get_player(db, m_batter_name)
            m_pitcher = get_player(db, m_pitcher_name)

            if not m_batter or not m_pitcher:
                st.error("Could not find one or both players.")
            else:
                st.markdown(f"### {m_batter.full_name} vs {m_pitcher.full_name}")
                
                bvp_df = get_bvp_matchup(db, m_batter.espn_id, m_pitcher.espn_id, min_pa=1)
                if not bvp_df.empty:
                    st.dataframe(bvp_df, use_container_width=True)
                else:
                    st.info("No historical matchups found.")

                col_b, col_p = st.columns(2)
                with col_b:
                    st.markdown("#### Batter Recent Form")
                    st.dataframe(get_player_recent_form(db, m_batter.espn_id, season), use_container_width=True)
                with col_p:
                    st.markdown("#### Pitcher Recent Form")
                    st.dataframe(get_pitcher_recent_form(db, m_pitcher.espn_id, season), use_container_width=True)

    # --- TAB 2: BATTER PROFILE ---
    with tab2:
        st.header("Batter Deep Dive")
        b_name = st.text_input("Search Batter", value="Shohei Ohtani", key="b_search")
        
        if st.button("Load Batter", key="btn_batter"):
            batter = get_player(db, b_name)
            if not batter:
                st.error("Batter not found.")
            else:
                st.subheader(batter.full_name)
                
                col_form, col_splits = st.columns(2)
                with col_form:
                    st.markdown("### Recent Form & Season Totals")
                    form_df = get_player_recent_form(db, batter.espn_id, season)
                    st.dataframe(form_df, use_container_width=True)
                
                with col_splits:
                    st.markdown("### Platoon Splits (LHP vs RHP)")
                    splits_df = get_batter_platoon_splits(db, batter.espn_id, season)
                    if not splits_df.empty:
                        st.dataframe(splits_df, use_container_width=True)
                    else:
                        st.info("No split data available (Handedness data may be missing).")

    # --- TAB 3: PITCHER PROFILE ---
    with tab3:
        st.header("Pitcher Deep Dive")
        p_name = st.text_input("Search Pitcher", value="Payton Tolle", key="p_search")
        
        if st.button("Load Pitcher", key="btn_pitcher"):
            pitcher = get_player(db, p_name)
            if not pitcher:
                st.error("Pitcher not found.")
            else:
                st.subheader(pitcher.full_name)
                
                st.markdown("### Recent Form & Season Totals")
                p_form_df = get_pitcher_recent_form(db, pitcher.espn_id, season)
                st.dataframe(p_form_df, use_container_width=True)

finally:
    db.close()