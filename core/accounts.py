"""noon seller accounts. id = noon partner id (id_partner in noon files, PRJ<id> in the seller portal).
All accounts take cost, tax and packs from the Wadi Enaya company in Odoo."""
import streamlit as st

ACCOUNTS = {
    "122300": "Wadi Enaya",
    "594989": "Core Vita",
    "183774": "Family Nectar",
}
DEFAULT_ACCOUNT = "122300"  # data uploaded before accounts existed belongs here


def name(acc):
    return ACCOUNTS.get(str(acc), f"Account {acc}")


def label(acc):
    return f"{name(acc)} · {acc}"


def current():
    return st.session_state.get("account")


def select(acc):
    st.session_state["account"] = str(acc)


def clear():
    st.session_state.pop("account", None)
