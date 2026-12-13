"""Names of the instruments that are no stocks, for installations without master data.

The seed (seed_db.py) creates the groups INDEX, COMMODITIES, METALS, CURRENCIES,
CRYPTO and ETP. Their names normally come from asset_info.db; until a title is
loaded there, the selection would only show codes like ^KS11 or ZN=F.
"""

NAMES = {
    # INDEX
    '^AXJO': 'S&P/ASX 200', '^BVSP': 'Ibovespa', '^DJI': 'Dow Jones Industrial Average',
    '^FCHI': 'CAC 40', '^GDAXI': 'DAX', '^HSI': 'Hang Seng', '^IBEX': 'IBEX 35',
    '^IXIC': 'NASDAQ Composite', '^KS11': 'KOSPI Composite', '^KS200': 'KOSPI 200',
    '^MDAXI': 'MDAX', '^MOVE': 'ICE BofA MOVE Index', '^N225': 'Nikkei 225', '^NDX': 'NASDAQ-100',
    '^NYA': 'NYSE Composite', '^PUT': 'CBOE S&P 500 PutWrite', '^RUT': 'Russell 2000',
    '^SDAXI': 'SDAX', '^SPX': 'S&P 500', '^SSMI': 'Swiss Market Index',
    '^STOXX50E': 'Euro Stoxx 50', '^TNX': 'US Treasury Yield 10 Years',
    '^TYX': 'US Treasury Yield 30 Years', '^VIX': 'CBOE Volatility Index',
    '^VIX3M': 'CBOE 3-Month Volatility', '^VIXEQ': 'CBOE S&P 500 Constituent Volatility',
    'DX-Y.NYB': 'US Dollar Index', 'HYG': 'iShares High Yield Corporate Bond ETF',
    'IXG': 'iShares Global Financials ETF', 'LQD': 'iShares Investment Grade Corporate Bond ETF',
    'TLT': 'iShares 20+ Year Treasury Bond ETF', 'ZN=F': '10-Year T-Note Futures',
    'ZT=F': '2-Year T-Note Futures',
    # COMMODITIES
    'BZ=F': 'Brent Crude Oil', 'CC=F': 'Cocoa', 'CT=F': 'Cotton', 'HO=F': 'Heating Oil',
    'KC=F': 'Coffee', 'LE=F': 'Live Cattle', 'NG=F': 'Natural Gas', 'RB=F': 'RBOB Gasoline',
    'SB=F': 'Sugar', 'ZC=F': 'Corn', 'ZS=F': 'Soybeans', 'ZW=F': 'Wheat',
    # METALS
    'GC=F': 'Gold', 'HG=F': 'Copper', 'PA=F': 'Palladium', 'PL=F': 'Platinum', 'SI=F': 'Silver',
    # CURRENCIES
    **{f'{a}{b}=X': f'{a}/{b}' for a, b in (
        ('EUR', 'USD'), ('GBP', 'USD'), *((c, 'EUR') for c in (
            'AUD', 'BRL', 'CAD', 'CHF', 'CNY', 'HKD', 'INR', 'JPY', 'KRW', 'MXN', 'NOK', 'SEK', 'SGD')))},
    # CRYPTO
    'BTC-EUR': 'Bitcoin EUR', 'ETH-EUR': 'Ethereum EUR', 'BNB-EUR': 'BNB EUR',
    'DOGE-EUR': 'Dogecoin EUR', 'SOL-EUR': 'Solana EUR', 'TRX-EUR': 'TRON EUR',
    'XMR-EUR': 'Monero EUR', 'XRP-EUR': 'XRP EUR',
    # ETP
    'EUNL.DE': 'iShares Core MSCI World (Acc)', 'VWCE.DE': 'Vanguard FTSE All-World (Acc)',
    'SXR8.DE': 'iShares Core S&P 500 (Acc)', 'EXS1.DE': 'iShares Core DAX',
    'EXSA.DE': 'iShares STOXX Europe 600 (Dist)', 'LYP6.DE': 'Amundi Core Stoxx Europe 600 (Acc)',
    'EUNM.DE': 'iShares MSCI EM (Acc)', 'XDWD.DE': 'Xtrackers MSCI World 1C',
    'EXXT.DE': 'iShares NASDAQ-100 (DE)', 'SXRV.DE': 'iShares NASDAQ 100 (Acc)',
    'XDWT.DE': 'Xtrackers MSCI World Information Technology', 'EXV1.DE': 'iShares STOXX Europe 600 Banks',
    '2B76.DE': 'iShares Automation & Robotics', 'ISPA.DE': 'iShares STOXX Global Select Dividend 100',
    'EXSB.DE': 'iShares DivDAX', 'EUNA.DE': 'iShares Core Global Aggregate Bond EUR Hedged',
    'EXX6.DE': 'iShares Germany Government Bond 10+yr', '4GLD.DE': 'Xetra-Gold',
    'XEON.DE': 'Xtrackers II EUR Overnight Rate Swap',
}
