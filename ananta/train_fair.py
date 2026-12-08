"""Offline historical fare estimation; not a deployed forecast."""
import argparse
from pathlib import Path

def main():
    import pandas as pd
    from catboost import CatBoostRegressor
    from sklearn.model_selection import GroupShuffleSplit
    from sklearn.metrics import mean_absolute_error
    p=argparse.ArgumentParser()
    p.add_argument("--csv",required=True)
    p.add_argument("--out",required=True)
    args=p.parse_args()
    df=pd.read_csv(args.csv)
    columns=["source_city","destination_city","airline","departure_time","stops","days_left"]
    required=set(columns+["class","flight","price"])
    if not required.issubset(df.columns):
        raise ValueError("Unexpected dataset columns: "+str(sorted(required-set(df.columns))))
    df=df.loc[df["class"].eq("Economy")].dropna(subset=columns+["flight","price"]).copy()
    df=df.loc[(df.price>0)&(df.days_left>=0)]
    groups=df.source_city.astype(str)+"|"+df.destination_city.astype(str)+"|"+df.flight.astype(str)
    train,test=next(GroupShuffleSplit(n_splits=1,test_size=.2,random_state=42).split(df,groups=groups))
    x=df[columns]; y=df.price
    model=CatBoostRegressor(iterations=350,depth=6,learning_rate=.08,loss_function="MAE",
                            random_seed=42,thread_count=2,verbose=False,allow_writing_files=False,
                            cat_features=columns[:-1])
    model.fit(x.iloc[train],y.iloc[train])
    predicted=model.predict(x.iloc[test])
    baseline=[float(y.iloc[train].median())]*len(test)
    print({"historical_holdout_mae":float(mean_absolute_error(y.iloc[test],predicted)),
           "median_baseline_mae":float(mean_absolute_error(y.iloc[test],baseline)),
           "train_rows":len(train),"test_rows":len(test),
           "warning":"Grouped historical holdout, not future-price validation"})
    Path(args.out).parent.mkdir(parents=True,exist_ok=True)
    model.save_model(args.out)

if __name__=="__main__":
    main()
