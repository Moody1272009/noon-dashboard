import streamlit as st

st.set_page_config(page_title="Noon Dashboard", page_icon="🟡", layout="wide")

nav = st.navigation([
    st.Page("views/dashboard.py", title="Noon Dashboard", icon="🟡", default=True),
    st.Page("views/inventory.py", title="Inventory", icon="📦", url_path="Inventory"),
    st.Page("views/pricing.py", title="Pricing", icon="💰", url_path="Pricing"),
    st.Page("views/upload_odoo.py", title="Upload and Odoo", icon="🔗", url_path="Upload_and_Odoo"),
])
nav.run()
