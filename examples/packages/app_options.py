import json, sys
import pandas as pd

df = pd.read_csv("sales.csv", **json.loads(sys.argv[1]))
g = df.groupby("region")["sales"]
print(getattr(g, "sum")() if len(sys.argv) < 3 else g.agg(sys.argv[2]))
