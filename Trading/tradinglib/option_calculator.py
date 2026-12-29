import streamlit as st
import numpy as np
from scipy.stats import norm

from tradinglib.i18n import t

class OptionCalculator:
    def __init__(self):
        """Render the Black-Scholes option price calculator with all parameter inputs."""
        st.title(t("optcalc.title"))

        self.option_type = st.selectbox(t("optcalc.type"), ["Put", "Call"])
        self.S = st.number_input(t("optcalc.spot"), value=100.0)
        self.K = st.number_input(t("optcalc.strike"), value=100.0)
        self.T = st.number_input(t("optcalc.years"), value=0.5)
        self.r = st.number_input(t("optcalc.rate"), value=2.0) / 100
        self.sigma = st.number_input(t("optcalc.vol"), value=20.0) / 100

        if st.button(t("optcalc.calculate")):
            price = self.calculate_option_price()
            st.success(t("optcalc.result", type=self.option_type, price=f"{price:.2f}"))

    def calculate_option_price(self):
        """Return the Black-Scholes price for the configured Call or Put option."""
        S, K, T, r, sigma = self.S, self.K, self.T, self.r, self.sigma

        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        d2 = d1 - sigma * np.sqrt(T)

        if self.option_type == "Call":
            price = S * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
        else:  # Put
            price = K * np.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)

        return price

## Run in Streamlit
#if __name__ == "__main__":

