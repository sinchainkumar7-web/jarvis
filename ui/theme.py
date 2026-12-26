"""Matte-obsidian gunmetal + ice-cyan + tactical amber-orange JARVIS HUD theme.

Inspired by classic tactical armor Rainmeter command-center interfaces.
Note: QLabel explicitly uses transparent background so no dark rectangular
boxes ever appear behind text on tinted panels or cards.
"""

JARVIS_QSS = """
QMainWindow, QWidget {
    background-color: #060709;
    color: #e8eef5;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QLabel {
    background-color: transparent;
}

/* ---- Tactical Gunmetal Sidebar ---- */
#sidebar {
    background-color: #0b0e12;
    border-right: 2px solid #232b35;
}

#brandTitle {
    color: #f0f6fc;
    font-size: 19px;
    font-weight: 800;
    letter-spacing: 5px;
}

#brandSub {
    color: #ff9c33;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.7px;
}

#sectionLabel {
    color: #ff9c33;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 1.6px;
    padding-top: 6px;
}

/* ---- Top Command Bar ---- */
#topBar {
    background-color: #090c10;
    border-bottom: 2px solid #232b35;
}

#chatTitle {
    font-size: 14px;
    font-weight: 700;
    color: #f1f5f9;
    letter-spacing: 0.6px;
}

/* ---- Advanced Settings Drawer ---- */
#settingsPanel {
    background-color: #0e1218;
    border-bottom: 1px solid #33404f;
}

#settingsTitle {
    color: #ff9c33;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 1.4px;
}

#warningNote {
    color: #ffb347;
    font-size: 11px;
}

#roadmapBox {
    background-color: #0f1319;
    border: 1px solid #27313d;
    border-left: 3px solid #38d6ff;
    border-radius: 4px;
    padding: 8px 10px;
    color: #8f9ead;
    font-size: 11px;
}

/* ---- Honest Status Badge ---- */
#statusBadge {
    border-radius: 4px;
    padding: 4px 11px;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 1.0px;
}

#statusBadge[state="online"] {
    background-color: #06211c;
    color: #2df0b5;
    border: 1px solid #0fa67d;
}

#statusBadge[state="local"] {
    background-color: #091d2b;
    color: #38d6ff;
    border: 1px solid #1a8fb8;
}

#statusBadge[state="offline"] {
    background-color: #12161c;
    color: #8d99a6;
    border: 1px solid #2c3540;
}

#statusBadge[state="busy"] {
    background-color: #2a1604;
    color: #ffaa44;
    border: 1px solid #ff8c1a;
}

#statusBadge[state="error"] {
    background-color: #29090d;
    color: #ff6b6b;
    border: 1px solid #dc2626;
}

/* ---- Armor-Plated Buttons ---- */
QPushButton {
    background-color: #12161d;
    color: #d6e0ea;
    border: 1px solid #2c3540;
    border-radius: 4px;
    padding: 6px 12px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #1a212b;
    border-color: #38d6ff;
    color: #ffffff;
}

QPushButton:pressed {
    background-color: #0f1f2c;
    border-color: #ff8c1a;
}

QPushButton:checked {
    background-color: #19130b;
    border: 1px solid #ff8c1a;
    color: #ffb347;
}

QPushButton:disabled {
    background-color: #0a0c0f;
    color: #414c59;
    border-color: #1a2028;
}

/* Sidebar Navigation Rail — angled bevel feel with amber active bar */
#sidebar QPushButton[navBtn="true"] {
    text-align: left;
    padding: 7px 12px;
    background-color: #11151b;
    border: 1px solid #242d37;
    border-left: 3px solid #33404f;
    border-radius: 3px;
    color: #b7c3cf;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.7px;
}

#sidebar QPushButton[navBtn="true"]:hover {
    background-color: #182029;
    border-color: #38d6ff;
    border-left: 3px solid #38d6ff;
    color: #f0f6fc;
}

#sidebar QPushButton[navBtn="true"]:checked {
    background-color: #1a150e;
    border: 1px solid #c96f16;
    border-left: 3px solid #ff8c1a;
    color: #ffbe66;
}

#primaryBtn {
    background-color: #0e2433;
    color: #e8f7ff;
    border: 1px solid #38d6ff;
    font-weight: 700;
    letter-spacing: 0.4px;
}

#primaryBtn:hover {
    background-color: #15374f;
    border-color: #7ce8ff;
    color: #ffffff;
}

#primaryBtn:pressed {
    background-color: #0a1b26;
}

#amberBtn {
    background-color: #241406;
    color: #ffd08a;
    border: 1px solid #ff8c1a;
    font-weight: 700;
    letter-spacing: 0.5px;
}

#amberBtn:hover {
    background-color: #3a2009;
    color: #ffffff;
}

#stopBtn {
    background-color: #300a0e;
    color: #fecaca;
    border: 1px solid #dc2626;
    font-weight: 800;
    letter-spacing: 0.9px;
}

#stopBtn:hover {
    background-color: #541016;
    color: #ffffff;
}

#stopBtn:disabled {
    background-color: #12090a;
    color: #543235;
    border-color: #291618;
}

#dangerIconBtn {
    background-color: transparent;
    color: #7a8694;
    border: 1px solid transparent;
    padding: 4px 8px;
}

#dangerIconBtn:hover {
    color: #fca5a5;
    border-color: #7f1d1d;
    background-color: #24090c;
}

/* ---- Conversation List ---- */
QListWidget {
    background-color: transparent;
    border: none;
    outline: none;
}

QListWidget::item {
    padding: 8px 10px;
    margin: 2px 0px;
    border-radius: 3px;
    color: #96a3b0;
    border: 1px solid transparent;
    border-left: 2px solid transparent;
}

QListWidget::item:hover {
    background-color: #141920;
    color: #e8eef5;
    border-color: #28313d;
}

QListWidget::item:selected {
    background-color: #101922;
    color: #7ce8ff;
    border: 1px solid #2b4e63;
    border-left: 3px solid #38d6ff;
    font-weight: 600;
}

/* ---- Inputs & Selectors ---- */
QLineEdit, QComboBox, QTextEdit {
    background-color: #090b0f;
    color: #e8eef5;
    border: 1px solid #2c3540;
    border-radius: 4px;
    padding: 6px 9px;
    selection-background-color: #1a6c8f;
}

QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border: 1px solid #38d6ff;
    background-color: #0c1015;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox QAbstractItemView {
    background-color: #0e1218;
    color: #e8eef5;
    border: 1px solid #38d6ff;
    selection-background-color: #18364a;
    selection-color: #ffffff;
}

/* ---- Chat Viewport & Tactical Bubbles ---- */
QScrollArea {
    background-color: #060709;
    border: none;
}

#chatScrollContent {
    background-color: #060709;
}

#userBubble {
    background-color: #0f1b24;
    border: 1px solid #268bb0;
    border-right: 3px solid #38d6ff;
    border-radius: 6px;
    padding: 10px 13px;
}

#assistantBubble {
    background-color: #0f1318;
    border: 1px solid #28323e;
    border-left: 3px solid #ff8c1a;
    border-radius: 6px;
    padding: 10px 13px;
}

#typingBubble {
    background-color: #11151b;
    border: 1px solid #ff8c1a;
    border-radius: 6px;
}

#systemBubble {
    background-color: #1a100c;
    border: 1px solid #7f2d18;
    border-left: 3px solid #ff8c1a;
    border-radius: 4px;
    padding: 8px 12px;
}

/* ---- Rainmeter-Style Welcome HUD Stage ---- */
#welcomeCard {
    background-color: #060709;
    border: none;
    padding: 6px;
}

#hudPanel {
    background-color: #0d1117;
    border: 1px solid #262f3a;
    border-radius: 5px;
}

#hudHeaderBar {
    background-color: #0b0f14;
    border: 1px solid #262f3a;
    border-top: 2px solid #38d6ff;
    border-radius: 4px;
}

#hudDateBadge {
    background-color: #161310;
    border: 1px solid #d97706;
    border-radius: 4px;
    padding: 4px 10px;
}

#hudDayBig {
    color: #f8fafc;
    font-size: 24px;
    font-weight: 800;
    letter-spacing: 1px;
}

#hudMonthSmall {
    color: #ff9c33;
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.5px;
}

#hudTitle {
    color: #f0f6fc;
    font-size: 13px;
    font-weight: 800;
    letter-spacing: 4px;
}

#hudSubtitle {
    color: #ff9c33;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.1px;
}

#hudSectionTitle {
    color: #ff9c33;
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.5px;
}

#hudMetricText {
    color: #dce6f0;
    font-size: 11px;
    font-weight: 600;
}

#hudClockBig {
    color: #f1f5f9;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 2px;
}

#hudClockMeta {
    color: #38d6ff;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}

#hudQuickBtn {
    background-color: #131820;
    color: #cfd8e3;
    border: 1px solid #2b3542;
    border-left: 2px solid #38d6ff;
    border-radius: 3px;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 700;
    text-align: left;
}

#hudQuickBtn:hover {
    background-color: #1c2430;
    border-color: #ff8c1a;
    border-left: 2px solid #ff8c1a;
    color: #ffffff;
}

#welcomeSubTitle {
    color: #e8eef5;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.6px;
}

#welcomeHint {
    color: #7d8b99;
    font-size: 11px;
}

#bubbleMeta {
    color: #38d6ff;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.8px;
}

#bubbleText {
    color: #e8eef5;
    font-size: 13px;
}

#composerBar {
    background-color: #090c10;
    border-top: 2px solid #232b35;
}

QScrollBar:vertical {
    background: #060709;
    width: 7px;
    margin: 0px;
}

QScrollBar::handle:vertical {
    background: #2b3542;
    border-radius: 3px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #ff8c1a;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""
