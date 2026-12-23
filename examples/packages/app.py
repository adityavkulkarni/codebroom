import pandas as pd

df = pd.read_csv("sales.csv")
print(df.groupby("region")["sales"].sum())
