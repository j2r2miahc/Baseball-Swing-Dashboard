import streamlit as st
import pandas as pd
import os
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from mpl_toolkits.axes_grid1.inset_locator import inset_axes
from pybaseball import statcast_batter, playerid_lookup
from datetime import date
import time

today = date.today()
current_year = today.year

# If we're in the off-season (before March), treat "current season" as last year's completed one
if today.month < 3:
    season_year = current_year - 1
else:
    season_year = current_year

season_start = f"{season_year}-03-01"
season_end = min(today, date(season_year, 10, 1)).strftime('%Y-%m-%d')

baseline_year = season_year - 1
baseline_start = f"{baseline_year}-03-01"
baseline_end = f"{baseline_year}-10-01"

CACHE_MAX_AGE_HOURS = 24

def is_cache_stale(filepath, max_age_hours=CACHE_MAX_AGE_HOURS):
    if not os.path.exists(filepath):
        return True
    age_seconds = time.time() - os.path.getmtime(filepath)
    return age_seconds > max_age_hours * 3600

st.set_page_config(page_title="Gunnar Henderson Dashboard", page_icon="⚾", layout="wide")

# ============================================================
# PLAYER SEARCH
# ============================================================
st.subheader("Search for a player")

col_a, col_b = st.columns(2)
with col_a:
    first_name = st.text_input("First name")
with col_b:
    last_name = st.text_input("Last name")

search_clicked = st.button("Search")

if search_clicked:
    if first_name and last_name:
        results = playerid_lookup(last_name.strip(), first_name.strip(), fuzzy=True)

        if len(results) == 0:
            st.error(f"No player found for '{first_name} {last_name}'. Check spelling and try again.")
        elif len(results) == 1:
            st.session_state['player_id'] = int(results.iloc[0]['key_mlbam'])
            st.session_state['player_name'] = f"{first_name.title()} {last_name.title()}"
            st.success(f"Found {st.session_state['player_name']} — loading data below.")
        else:
            st.session_state['search_results'] = results
    else:
        st.error("Please enter both first and last name.")

if 'search_results' in st.session_state:
    results = st.session_state['search_results']
    st.warning("Multiple players found — select the correct one:")

    def format_player_option(row):
        first_year = int(row['mlb_played_first'])
        last_year = int(row['mlb_played_last'])
        status = "Active" if last_year == 2026 else f"Last played {last_year}"
        return f"{row['name_first']} {row['name_last']} — debut {first_year}, {status}"

    options = [format_player_option(row) for _, row in results.iterrows()]
    chosen = st.selectbox("Select player", options)

    if st.button("Confirm selection"):
        chosen_index = options.index(chosen)
        chosen_row = results.iloc[chosen_index]
        st.session_state['player_id'] = int(chosen_row['key_mlbam'])
        st.session_state['player_name'] = f"{chosen_row['name_first'].title()} {chosen_row['name_last'].title()}"
        del st.session_state['search_results']
        st.rerun()

if 'player_id' not in st.session_state:
    st.info("👆 Search for a player above to get started.")
    st.stop()

player_id = st.session_state['player_id']
player_name = st.session_state['player_name']

st.title(f"{player_name}: Swing Decisions & Contact Quality")
st.write(f"{season_year} season, through {date.today().strftime('%B %d')}")

# ============================================================
# LOAD DATA (cached per player)
# ============================================================
csv_filename = f'player_{player_id}_{season_year}.csv'

if not is_cache_stale(csv_filename):
    df = pd.read_csv(csv_filename)
else:
    with st.spinner(f"Pulling {season_year} data for {player_name}... this can take up to 30 seconds."):
        df = statcast_batter(season_start, season_end, player_id)
        df.to_csv(csv_filename, index=False)


csv_filename_2025 = f'player_{player_id}_{baseline_year}.csv'

if os.path.exists(csv_filename_2025):
    df_2025 = pd.read_csv(csv_filename_2025)
else:
    with st.spinner(f"Pulling {baseline_year} baseline data for {player_name}..."):
        df_2025 = statcast_batter(baseline_start, baseline_end, player_id)
        df_2025.to_csv(csv_filename_2025, index=False)


df['game_date'] = pd.to_datetime(df['game_date'])
df['month'] = df['game_date'].dt.month

def generate_takeaway(m26, m25, monthly_df):
    sentences = []

    if m25 is not None:
        chase_delta = m26['chase_rate'] - m25['chase_rate']
        if abs(chase_delta) >= 0.02:
            direction = "risen" if chase_delta > 0 else "improved (dropped)"
            sentences.append(f"Chase rate has {direction} {abs(chase_delta):.1%} compared to 2025.")

        hh_delta = m26['hard_hit_pct'] - m25['hard_hit_pct']
        if abs(hh_delta) >= 0.02:
            direction = "improved" if hh_delta > 0 else "declined"
            sentences.append(f"Hard-hit rate has {direction} {abs(hh_delta):.1%} compared to 2025.")

    first_month_chase = monthly_df['Chase Rate'].dropna().iloc[0]
    last_month_chase = monthly_df['Chase Rate'].dropna().iloc[-1]
    trend_delta = last_month_chase - first_month_chase
    if abs(trend_delta) >= 0.02:
        direction = "increased" if trend_delta > 0 else "decreased"
        sentences.append(f"Within the season, chase rate has {direction} {abs(trend_delta):.1%} from the first to most recent month tracked.")

    if not sentences:
        sentences.append("No major swing-decision or contact-quality shifts detected this season.")

    return " ".join(sentences)


# ============================================================
# BARREL CLASSIFICATION
# ============================================================
def is_barrel(ev, la):
    if pd.isna(ev) or pd.isna(la):
        return False
    if ev < 98:
        return False
    if ev >= 116:
        return 8 <= la <= 50
    lower_bound = 26 - (26 - 8) / (116 - 98) * (ev - 98)
    upper_bound = 30 + (50 - 30) / (116 - 98) * (ev - 98)
    return lower_bound <= la <= upper_bound

def calculate_metrics(raw_df):
    raw_df = raw_df.copy()
    raw_df['is_swing'] = raw_df['description'].isin(swing_descriptions)
    raw_df['out_zone'] = raw_df['zone'] >= 11
    raw_df['is_contact'] = raw_df['is_swing'] & ~raw_df['description'].isin(whiff_descriptions)
    raw_df['is_hard_hit'] = raw_df['launch_speed'] >= 95
    raw_df['is_barrel'] = raw_df.apply(lambda row: is_barrel(row['launch_speed'], row['launch_angle']), axis=1)

    valid = raw_df[raw_df['zone'].notna()]
    batted = raw_df[raw_df['launch_speed'].notna()]

    chase = valid[valid['out_zone']]['is_swing'].mean()
    zone_contact = valid[(~valid['out_zone']) & (valid['is_swing'])]['is_contact'].mean()
    hard_hit = batted['is_hard_hit'].mean()
    barrel = batted['is_barrel'].mean()

    return {
        'chase_rate': chase,
        'zone_contact_pct': zone_contact,
        'hard_hit_pct': hard_hit,
        'barrel_rate': barrel,
        'out_zone_count': len(valid[valid['out_zone']]),
        'in_zone_swing_count': len(valid[(~valid['out_zone']) & (valid['is_swing'])]),
        'batted_ball_count': len(batted),
    }

# ============================================================
# FLAGS
# ============================================================
swing_descriptions = ['swinging_strike', 'swinging_strike_blocked', 'foul', 'foul_tip', 'hit_into_play']
whiff_descriptions = ['swinging_strike', 'swinging_strike_blocked']

df['is_swing'] = df['description'].isin(swing_descriptions)
df['out_zone'] = df['zone'] >= 11
df['is_chase'] = df['is_swing'] & df['out_zone']
df['is_contact'] = df['is_swing'] & ~df['description'].isin(whiff_descriptions)
df['is_hard_hit'] = df['launch_speed'] >= 95
df['is_barrel'] = df.apply(lambda row: is_barrel(row['launch_speed'], row['launch_angle']), axis=1)

df = df.copy()

# ============================================================
# FILTERED SUBSETS
# ============================================================
valid_zone = df['zone'].notna()
df_valid = df[valid_zone].copy()

has_launch_data = df['launch_speed'].notna()
batted_balls = df[has_launch_data].copy()

# ============================================================
# SEASON METRICS
# ============================================================
chase_rate = df_valid[df_valid['out_zone']]['is_swing'].mean()
zone_contact_pct = df_valid[(~df_valid['out_zone']) & (df_valid['is_swing'])]['is_contact'].mean()
hard_hit_pct = batted_balls['is_hard_hit'].mean()
barrel_rate = batted_balls['is_barrel'].mean()

st.header("Season Overview")
col1, col2, col3, col4 = st.columns(4)

# ============================================================
# MONTHLY TRENDS
# ============================================================
monthly_chase = df_valid[df_valid['out_zone']].groupby('month')['is_swing'].mean()
monthly_zone_contact = df_valid[(~df_valid['out_zone']) & (df_valid['is_swing'])].groupby('month')['is_contact'].mean()
monthly_hard_hit = batted_balls.groupby('month')['is_hard_hit'].mean()
monthly_barrel = batted_balls.groupby('month')['is_barrel'].mean()

monthly_summary = pd.DataFrame({
    'Chase Rate': monthly_chase,
    'Zone Contact %': monthly_zone_contact,
    'Hard-Hit %': monthly_hard_hit,
    'Barrel Rate': monthly_barrel
})

month_names = {3: 'March', 4: 'April', 5: 'May', 6: 'June', 7: 'July', 8: 'August'}
monthly_summary.index = monthly_summary.index.map(month_names)

month_order = ['March', 'April', 'May', 'June', 'July', 'August']
monthly_summary.index = pd.Categorical(monthly_summary.index, categories=month_order, ordered=True)

st.header("Monthly Trends")
st.line_chart(monthly_summary)
st.caption("All metrics shown as a rate (0.30 = 30%). Toggle checkboxes above to compare metrics with similar scales.")

st.subheader("Select metrics to display")
show_chase = st.checkbox("Chase Rate", value=True)
show_zone_contact = st.checkbox("Zone Contact %", value=True)
show_hard_hit = st.checkbox("Hard-Hit %", value=False)
show_barrel = st.checkbox("Barrel Rate", value=False)

if show_barrel:
    st.caption("⚠️ Barrel rate is based on small monthly sample sizes (barrels are rare events) — treat month-to-month swings with caution.")

selected_columns = []
if show_chase:
    selected_columns.append('Chase Rate')
if show_zone_contact:
    selected_columns.append('Zone Contact %')
if show_hard_hit:
    selected_columns.append('Hard-Hit %')
if show_barrel:
    selected_columns.append('Barrel Rate')

if selected_columns:
    st.line_chart(monthly_summary[selected_columns])
else:
    st.info("Select at least one metric to display.")

# ============================================================
# SEASON METRIC CARDS + SAMPLE SIZE WARNINGS
# ============================================================
out_zone_count = len(df_valid[df_valid['out_zone']])
in_zone_swing_count = len(df_valid[(~df_valid['out_zone']) & (df_valid['is_swing'])])
batted_ball_count = len(batted_balls)

with col1:
    st.metric("Chase Rate", f"{chase_rate:.1%}", help=f"Based on {out_zone_count} out-of-zone pitches")
with col2:
    st.metric("Zone Contact %", f"{zone_contact_pct:.1%}", help=f"Based on {in_zone_swing_count} in-zone swings")
with col3:
    st.metric("Hard-Hit %", f"{hard_hit_pct:.1%}", help=f"Based on {batted_ball_count} batted balls")
with col4:
    st.metric("Barrel Rate", f"{barrel_rate:.1%}", help=f"Based on {batted_ball_count} batted balls")

SAMPLE_THRESHOLD = 20
warnings = []
if out_zone_count < SAMPLE_THRESHOLD:
    warnings.append(f"⚠️ Chase rate is based on only {out_zone_count} out-of-zone pitches — small sample, interpret with caution.")
if in_zone_swing_count < SAMPLE_THRESHOLD:
    warnings.append(f"⚠️ Zone-contact % is based on only {in_zone_swing_count} in-zone swings — small sample, interpret with caution.")
if batted_ball_count < SAMPLE_THRESHOLD:
    warnings.append(f"⚠️ Hard-hit %/Barrel rate are based on only {batted_ball_count} batted balls — small sample, interpret with caution.")

for w in warnings:
    st.warning(w)

# ============================================================
# CHASE LOCATION DATA (used by density heatmap + quadrant chart)
# ============================================================
chases = df[df['is_chase'] == True].copy()

def get_quadrant(row):
    horizontal = 'Left' if row['plate_x'] < 0 else 'Right'
    vertical = 'Up' if row['plate_z'] > 2.5 else 'Down'
    return f"{vertical}-{horizontal}"

chases['quadrant'] = chases.apply(get_quadrant, axis=1)
quadrant_counts = chases['quadrant'].value_counts()

# ============================================================
# CHASE DENSITY HEATMAP
# ============================================================
st.header("Chase Density")

fig3, ax3 = plt.subplots(figsize=(6, 6))
hb = ax3.hist2d(chases['plate_x'], chases['plate_z'], bins=15, cmap='YlOrRd')

zone3 = Rectangle((-0.83, 1.5), 1.66, 2.0, linewidth=2, edgecolor='black', facecolor='none')
ax3.add_patch(zone3)

ax3.set_xlim(-2.5, 2.5)
ax3.set_ylim(0, 5)
ax3.set_aspect('equal')
ax3.set_xlabel('Horizontal location (ft)')
ax3.set_ylabel('Height (ft)')
ax3.set_title(f"{player_name}: Chase Density")
fig3.colorbar(hb[3], ax=ax3, label='Number of chases')

st.pyplot(fig3)

# ============================================================
# CHASE QUADRANT HEATMAP
# ============================================================
max_count = quadrant_counts.max()
cmap = plt.get_cmap('YlOrRd')

quadrant_boxes = {
    'Up-Left': (-2.5, 2.5, 2.5, 2.5),
    'Up-Right': (0, 2.5, 2.5, 2.5),
    'Down-Left': (-2.5, 0, 2.5, 2.5),
    'Down-Right': (0, 0, 2.5, 2.5),
}

fig4, ax4 = plt.subplots(figsize=(6, 6))
for quad_name, (x, y, w, h) in quadrant_boxes.items():
    count = quadrant_counts.get(quad_name, 0)
    color = cmap(count / max_count)
    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='white', linewidth=1)
    ax4.add_patch(rect)
    ax4.text(x + w/2, y + h/2, f"{quad_name}\n{count}", ha='center', va='center', fontsize=11, fontweight='bold')

zone4 = Rectangle((-0.83, 1.5), 1.66, 2.0, linewidth=2, edgecolor='black', facecolor='none')
ax4.add_patch(zone4)

ax4.set_xlim(-2.5, 2.5)
ax4.set_ylim(0, 5)
ax4.set_aspect('equal')
ax4.set_xlabel('Horizontal location (ft)')
ax4.set_ylabel('Height (ft)')
ax4.set_title(f"{player_name}: Chase Quadrants")

st.pyplot(fig4)

# ============================================================
# 13-ZONE CLASSIFICATION (used by remaining charts)
# ============================================================
def get_zone_label(row):
    if row['out_zone']:
        h = 'Left' if row['plate_x'] < 0 else 'Right'
        v = 'Up' if row['plate_z'] > 2.5 else 'Down'
        return f"Out-{v}-{h}"
    else:
        x_left = -0.83 + 1.66/3
        x_right = -0.83 + 2*1.66/3
        z_low = 1.5 + 2.0/3
        z_high = 1.5 + 2*2.0/3
        horiz = 'Left' if row['plate_x'] < x_left else ('Right' if row['plate_x'] > x_right else 'Center')
        vert = 'High' if row['plate_z'] > z_high else ('Low' if row['plate_z'] < z_low else 'Mid')
        return f"In-{vert}-{horiz}"

df_valid['zone_label'] = df_valid.apply(get_zone_label, axis=1)

zone_swings = df_valid[df_valid['is_swing'] == True]
whiff_by_zone = zone_swings.groupby('zone_label')['is_contact'].apply(lambda x: 1 - x.mean())
contact_by_zone = zone_swings.groupby('zone_label')['is_contact'].mean()
swing_counts_by_zone = zone_swings.groupby('zone_label').size()

pitch_counts_by_zone = df_valid.groupby('zone_label').size()
swing_rate_by_zone = df_valid.groupby('zone_label')['is_swing'].mean()

SAMPLE_THRESHOLD_ZONE = 20

zone_geometry = {
    'In-High-Left':   (-0.83, 1.5 + 2*2/3, 1.66/3, 2/3),
    'In-High-Center': (-0.83 + 1.66/3, 1.5 + 2*2/3, 1.66/3, 2/3),
    'In-High-Right':  (-0.83 + 2*1.66/3, 1.5 + 2*2/3, 1.66/3, 2/3),
    'In-Mid-Left':    (-0.83, 1.5 + 2/3, 1.66/3, 2/3),
    'In-Mid-Center':  (-0.83 + 1.66/3, 1.5 + 2/3, 1.66/3, 2/3),
    'In-Mid-Right':   (-0.83 + 2*1.66/3, 1.5 + 2/3, 1.66/3, 2/3),
    'In-Low-Left':    (-0.83, 1.5, 1.66/3, 2/3),
    'In-Low-Center':  (-0.83 + 1.66/3, 1.5, 1.66/3, 2/3),
    'In-Low-Right':   (-0.83 + 2*1.66/3, 1.5, 1.66/3, 2/3),
    'Out-Up-Left':    (-2.5, 2.5, 2.5, 2.5),
    'Out-Up-Right':   (0, 2.5, 2.5, 2.5),
    'Out-Down-Left':  (-2.5, 0, 2.5, 2.5),
    'Out-Down-Right': (0, 0, 2.5, 2.5),
}

# ============================================================
# IN-ZONE WHIFF RATE (zoomed, 9 cells)
# ============================================================
in_zone_geometry = {k: v for k, v in zone_geometry.items() if k.startswith('In-')}

fig5, ax5 = plt.subplots(figsize=(6, 6), dpi=150)
max_whiff = whiff_by_zone.max()

for zone_name, (x, y, w, h) in in_zone_geometry.items():
    count = swing_counts_by_zone.get(zone_name, 0)
    if count < SAMPLE_THRESHOLD_ZONE:
        color = 'lightgray'
        label_text = f"n={count}"
    else:
        whiff_rate = whiff_by_zone.get(zone_name, 0)
        color = cmap(whiff_rate / max_whiff)
        label_text = f"{whiff_rate:.0%}"

    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='black', linewidth=2)
    ax5.add_patch(rect)
    ax5.text(x + w/2, y + h/2, label_text, ha='center', va='center', fontsize=16, fontweight='bold')

zone5 = Rectangle((-0.83, 1.5), 1.66, 2.0, linewidth=4, edgecolor='black', facecolor='none')
ax5.add_patch(zone5)

ax5.set_xlim(-1.0, 1.0)
ax5.set_ylim(1.35, 3.65)
ax5.set_aspect('equal')
ax5.axis('off')
ax5.set_title(f"{player_name}: In-Zone Whiff Rate", fontsize=12)

st.pyplot(fig5)

# ============================================================
# SWING RATE BY ZONE (13 zones, inset view)
# ============================================================
fig7, ax7 = plt.subplots(figsize=(8, 8), dpi=150)
cmap7 = plt.get_cmap('YlOrRd')
max_swing = swing_rate_by_zone.max()

outer_geometry = {k: v for k, v in zone_geometry.items() if k.startswith('Out-')}
for zone_name, (x, y, w, h) in outer_geometry.items():
    count = pitch_counts_by_zone.get(zone_name, 0)
    color = 'lightgray' if count < SAMPLE_THRESHOLD_ZONE else cmap7(swing_rate_by_zone.get(zone_name, 0) / max_swing)
    label_text = f"n={count}" if count < SAMPLE_THRESHOLD_ZONE else f"{swing_rate_by_zone.get(zone_name, 0):.0%}"
    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='black', linewidth=2)
    ax7.add_patch(rect)
    ax7.text(x + w/2, y + h/2, label_text, ha='center', va='center', fontsize=13, fontweight='bold')

ax7.set_xlim(-2.5, 2.5)
ax7.set_ylim(0, 5)
ax7.set_aspect('equal')
ax7.axis('off')
ax7.set_title(f"{player_name}: Swing Rate by Zone", fontsize=12)

axins = inset_axes(ax7, width="50%", height="50%", loc='center')
inner_geometry = {k: v for k, v in zone_geometry.items() if k.startswith('In-')}
for zone_name, (x, y, w, h) in inner_geometry.items():
    count = pitch_counts_by_zone.get(zone_name, 0)
    color = 'lightgray' if count < SAMPLE_THRESHOLD_ZONE else cmap7(swing_rate_by_zone.get(zone_name, 0) / max_swing)
    label_text = f"n={count}" if count < SAMPLE_THRESHOLD_ZONE else f"{swing_rate_by_zone.get(zone_name, 0):.0%}"
    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='black', linewidth=1.5)
    axins.add_patch(rect)
    axins.text(x + w/2, y + h/2, label_text, ha='center', va='center', fontsize=9, fontweight='bold')

axins.set_xlim(-0.83, 0.83)
axins.set_ylim(1.5, 3.5)
axins.set_aspect('equal')
axins.axis('off')

st.pyplot(fig7)

# ============================================================
# HYBRID: CHASE RATE (outside) vs CONTACT RATE (inside)
# ============================================================
fig8, ax8 = plt.subplots(figsize=(8, 8), dpi=150)
cmap8 = plt.get_cmap('YlOrRd')
max_chase = swing_rate_by_zone[[k for k in swing_rate_by_zone.index if k.startswith('Out-')]].max()
max_contact = contact_by_zone.max()

for zone_name, (x, y, w, h) in outer_geometry.items():
    count = pitch_counts_by_zone.get(zone_name, 0)
    if count < SAMPLE_THRESHOLD_ZONE:
        color = 'lightgray'
        label_text = f"n={count}"
    else:
        rate = swing_rate_by_zone.get(zone_name, 0)
        color = cmap8(rate / max_chase)
        label_text = f"{rate:.0%}"
    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='black', linewidth=2)
    ax8.add_patch(rect)
    ax8.text(x + w/2, y + h/2, label_text, ha='center', va='center', fontsize=13, fontweight='bold')

ax8.set_xlim(-2.5, 2.5)
ax8.set_ylim(0, 5)
ax8.set_aspect('equal')
ax8.axis('off')
ax8.set_title(f"{player_name}: Chase Rate (outside) vs. Contact Rate (inside)", fontsize=11)

axins8 = inset_axes(ax8, width="50%", height="50%", loc='center')
for zone_name, (x, y, w, h) in inner_geometry.items():
    count = swing_counts_by_zone.get(zone_name, 0)
    if count < SAMPLE_THRESHOLD_ZONE:
        color = 'lightgray'
        label_text = f"n={count}"
    else:
        rate = contact_by_zone.get(zone_name, 0)
        color = cmap8(rate / max_contact)
        label_text = f"{rate:.0%}"
    rect = Rectangle((x, y), w, h, facecolor=color, edgecolor='black', linewidth=1.5)
    axins8.add_patch(rect)
    axins8.text(x + w/2, y + h/2, label_text, ha='center', va='center', fontsize=9, fontweight='bold')

axins8.set_xlim(-0.83, 0.83)
axins8.set_ylim(1.5, 3.5)
axins8.set_aspect('equal')
axins8.axis('off')

st.pyplot(fig8)
st.caption("Outside the zone: darker red = higher chase rate. Inside the zone: darker red = higher contact rate.")


pitch_type_counts = df['pitch_type'].value_counts()
st.write(pitch_type_counts)



chase_by_pitch = df_valid[df_valid['out_zone']].groupby('pitch_type')['is_swing'].mean()
chase_pitch_counts = df_valid[df_valid['out_zone']].groupby('pitch_type').size()

whiff_by_pitch = df_valid[df_valid['is_swing']].groupby('pitch_type')['is_contact'].apply(lambda x: 1 - x.mean())
whiff_pitch_counts = df_valid[df_valid['is_swing']].groupby('pitch_type').size()

PITCH_SAMPLE_THRESHOLD = 20

pitch_types = sorted(df_valid['pitch_type'].dropna().unique())

pitch_type_names = {
    'FF': 'Four-Seam',
    'SI': 'Sinker',
    'SL': 'Slider',
    'FC': 'Cutter',
    'ST': 'Sweeper',
    'CH': 'Changeup',
    'CU': 'Curveball',
    'FS': 'Splitter',
    'KC': 'Knuckle Curve',
    'SV': 'Slurve',
}
pitch_labels = [pitch_type_names.get(pt, pt) for pt in pitch_types]

x_positions = range(len(pitch_types))
bar_width = 0.35

fig9, ax9 = plt.subplots(figsize=(10, 6))

for i, pt in enumerate(pitch_types):
    c_count = chase_pitch_counts.get(pt, 0)
    c_rate = chase_by_pitch.get(pt, 0)
    c_color = 'lightgray' if c_count < PITCH_SAMPLE_THRESHOLD else 'crimson'
    ax9.bar(i - bar_width/2, c_rate, width=bar_width, color=c_color)
    label = f"n={c_count}" if c_count < PITCH_SAMPLE_THRESHOLD else f"{c_rate:.0%}"
    ax9.text(i - bar_width/2, c_rate + 0.02, label, ha='center', fontsize=8)

    w_count = whiff_pitch_counts.get(pt, 0)
    w_rate = whiff_by_pitch.get(pt, 0)
    w_color = 'lightgray' if w_count < PITCH_SAMPLE_THRESHOLD else 'steelblue'
    ax9.bar(i + bar_width/2, w_rate, width=bar_width, color=w_color)
    label = f"n={w_count}" if w_count < PITCH_SAMPLE_THRESHOLD else f"{w_rate:.0%}"
    ax9.text(i + bar_width/2, w_rate + 0.02, label, ha='center', fontsize=8)

ax9.set_xticks(list(x_positions))
ax9.set_xticklabels(pitch_labels, rotation=30, ha='right')
ax9.set_ylabel('Rate')
ax9.set_title(f"{player_name}: Chase Rate vs. Whiff Rate by Pitch Type")
ax9.legend(handles=[
    plt.Rectangle((0,0),1,1, color='crimson', label='Chase Rate'),
    plt.Rectangle((0,0),1,1, color='steelblue', label='Whiff Rate')
])

st.pyplot(fig9)



st.header("Season Comparison: 2026 vs. 2025")

if len(df_2025) == 0:
    st.info(f"{player_name} has no 2025 Statcast data — likely a rookie or first full season in 2026. No baseline available.")
else:
    metrics_2026 = calculate_metrics(df)
    metrics_2025 = calculate_metrics(df_2025)

    comp_col1, comp_col2, comp_col3, comp_col4 = st.columns(4)

    with comp_col1:
        delta = metrics_2026['chase_rate'] - metrics_2025['chase_rate']
        st.metric("Chase Rate", f"{metrics_2026['chase_rate']:.1%}",
                   delta=f"{delta:+.1%} vs 2025", delta_color="inverse")
    with comp_col2:
        delta = metrics_2026['zone_contact_pct'] - metrics_2025['zone_contact_pct']
        st.metric("Zone Contact %", f"{metrics_2026['zone_contact_pct']:.1%}",
                   delta=f"{delta:+.1%} vs 2025", delta_color="normal")
    with comp_col3:
        delta = metrics_2026['hard_hit_pct'] - metrics_2025['hard_hit_pct']
        st.metric("Hard-Hit %", f"{metrics_2026['hard_hit_pct']:.1%}",
                   delta=f"{delta:+.1%} vs 2025", delta_color="normal")
    with comp_col4:
        delta = metrics_2026['barrel_rate'] - metrics_2025['barrel_rate']
        st.metric("Barrel Rate", f"{metrics_2026['barrel_rate']:.1%}",
                   delta=f"{delta:+.1%} vs 2025", delta_color="normal")

    st.caption(f"2025 baseline: {metrics_2025['out_zone_count']} out-of-zone pitches, {metrics_2025['batted_ball_count']} batted balls.")

    takeaway = generate_takeaway(metrics_2026, metrics_2025, monthly_summary)
    st.subheader("Takeaway")
    st.write(takeaway)