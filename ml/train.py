"""Run from project root: python -m ml.train. No network access needed."""
from __future__ import annotations
import json, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import joblib
import sklearn
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.pipeline import Pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import Ridge
from sklearn.ensemble import RandomForestRegressor, RandomForestClassifier, HistGradientBoostingRegressor
from sklearn.metrics import (mean_absolute_error, mean_squared_error, r2_score,
                             precision_score, recall_score, f1_score, accuracy_score,
                             balanced_accuracy_score, confusion_matrix, average_precision_score,
                             roc_auc_score)
from ml.features import normalize_rows, make_features, feature_groups, eligible, TARGET, CURRENT

ROOT = Path(__file__).resolve().parents[1]
SEED = 42
N_JOBS = 2
SPLITS = ['train','validation','test']

def pipe(model, scale=False):
    steps = [('imputer', SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True))]
    if scale: steps.append(('scaler',StandardScaler()))
    return Pipeline(steps+[('model',model)])

def regression(y,p):
    return {'mae_c':float(mean_absolute_error(y,p)),
            'rmse_c':float(np.sqrt(mean_squared_error(y,p))),
            'r2':float(r2_score(y,p)), 'within_1c':float(np.mean(np.abs(np.asarray(y)-p)<=1))}

def classification(y,p,threshold):
    pred=(p>=threshold).astype(int)
    tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
    return {'threshold':float(threshold),'accuracy':float(accuracy_score(y,pred)),
            'balanced_accuracy':float(balanced_accuracy_score(y,pred)),
            'precision':float(precision_score(y,pred,zero_division=0)),
            'recall':float(recall_score(y,pred,zero_division=0)),
            'f1':float(f1_score(y,pred,zero_division=0)),
            'average_precision':float(average_precision_score(y,p)),
            'roc_auc':float(roc_auc_score(y,p)),
            'tn':int(tn),'fp':int(fp),'fn':int(fn),'tp':int(tp),
            'false_positive_rate':float(fp/max(tn+fp,1))}

def load_data():
    frames=[]
    for split in SPLITS:
        d=pd.read_csv(ROOT/'splits'/f'{split}.csv')
        d['split']=split
        frames.append(d)
    raw=pd.concat(frames,ignore_index=True)
    d=normalize_rows(raw)
    assert len(d)==len(raw) and d['split'].notna().all(), 'Unexpected gaps or duplicates'
    # Enforce target boundary independently instead of trusting CSV metadata.
    within = d['split'].eq(d['split'].shift(-20))
    d.loc[~within,TARGET]=np.nan
    check=d[TARGET].notna()
    assert np.allclose(d.loc[check,TARGET], d.indoor_temperature.shift(-20).loc[check])
    return d

def main():
    for folder in ['models','processed','reports']: (ROOT/folder).mkdir(exist_ok=True)
    d=load_data()
    x=make_features(d)
    groups=feature_groups(x)
    assert not set(x) & {TARGET,'true_occupancy_count','fault_label','fault_type','estimated_energy_kwh','attendance_count'}
    live_ok=eligible(d)&x['dht_coverage_60'].ge(.8)&x['outdoor_temperature_lag_60'].notna()
    masks={s:d['split'].eq(s) for s in SPLITS}
    reg_masks={s:masks[s]&live_ok&d[TARGET].notna() for s in SPLITS}
    fault_masks={s:masks[s]&live_ok&x['dht_coverage_60'].ge(.8)&d.fault_label.notna() for s in SPLITS}
    results={'data_provenance':'Synthetic classroom/AC/fault data; archive weather; not field validation',
             'sklearn_version':sklearn.__version__,'step_min':3,'horizon_min':60,
             'source_split_sha256':{s:hashlib.sha256((ROOT/'splits'/f'{s}.csv').read_bytes()).hexdigest() for s in SPLITS},
             'split_counts':{s:{'raw':int(masks[s].sum()),'forecast_eligible':int(reg_masks[s].sum()),
                               'fault_eligible':int(fault_masks[s].sum()),
                               'fault_positive_eligible':int(d.loc[fault_masks[s],'fault_label'].sum())} for s in SPLITS},
             'forecast':{}, 'fault':{}}
    # Interpretable reusable preprocessed CSVs. Feature missingness is preserved in
    # engineered CSV; fitted model pipelines impute from training subset only.
    for s in SPLITS:
        out=x.loc[masks[s]].copy()
        out.insert(0,'timestamp',out.index.tz_convert('Asia/Kolkata').astype(str))
        out[TARGET]=d.loc[masks[s],TARGET]
        out['fault_label']=d.loc[masks[s],'fault_label']
        out['forecast_eligible']=reg_masks[s].loc[masks[s]].astype(int)
        out['fault_eligible']=fault_masks[s].loc[masks[s]].astype(int)
        out.to_csv(ROOT/'processed'/f'{s}_engineered.csv',index=False,float_format='%.6f')

    for key in ['forecast_live','forecast_schedule']:
        cols=groups[key]; X=x[cols]
        train=reg_masks['train']; val=reg_masks['validation']; test=reg_masks['test']
        y=d[TARGET]
        candidates={
            'ridge':pipe(Ridge(alpha=10),True),
            'random_forest':pipe(RandomForestRegressor(n_estimators=120,max_depth=15,min_samples_leaf=4,n_jobs=N_JOBS,random_state=SEED)),
            'hist_gradient_boosting':pipe(HistGradientBoostingRegressor(max_iter=180,max_leaf_nodes=31,l2_regularization=1,random_state=SEED)),
        }
        scores={'persistence':regression(y[val],d.loc[val,'indoor_temperature'].to_numpy())}
        # Forecast target is future observed temperature, not action or simulated latent state.
        for name,model in candidates.items():
            model.fit(X.loc[train],y[train])
            scores[name]=regression(y[val],model.predict(X.loc[val]))
            print(key,name,scores[name],flush=True)
        winner=min(candidates,key=lambda n:scores[n]['mae_c'])
        model=candidates[winner]
        test_pred=model.predict(X.loc[test])
        out=pd.DataFrame({'timestamp':X.index[test].tz_convert('Asia/Kolkata').astype(str),
                          'actual_c':y[test].to_numpy(),'predicted_c':test_pred,
                          'persistence_c':d.loc[test,'indoor_temperature'].to_numpy()})
        out.to_csv(ROOT/'reports'/f'{key}_test_predictions.csv',index=False)
        results['forecast'][key]={'selected_model':winner,'validation':scores,
                                  'test':regression(y[test],test_pred),
                                  'test_persistence':regression(y[test],d.loc[test,'indoor_temperature'].to_numpy()),
                                  'feature_count':len(cols)}
        bg=X.loc[train].sample(n=min(48,int(train.sum())),random_state=SEED)
        joblib.dump({'pipeline':model,'features':cols,'model_name':winner,'background':bg,
                     'horizon_min':60,'provenance':results['data_provenance']},ROOT/'models'/f'{key}.joblib',compress=3)
        # Also export model-ready numerical matrices (including imputer indicators,
        # and scaling for ridge) with untouched labels and timestamps.
        transform=model[:-1]
        names=transform.get_feature_names_out(cols)
        for s,mask in reg_masks.items():
            ready=pd.DataFrame(transform.transform(X.loc[mask]),columns=names)
            ready.insert(0,'timestamp',X.index[mask].tz_convert('Asia/Kolkata').astype(str))
            ready[TARGET]=y[mask].to_numpy()
            ready.to_csv(ROOT/'processed'/f'{key}_{s}_ready.csv',index=False,float_format='%.6f')

    cols=groups['fault']; X=x[cols]; y=d.fault_label.astype(int)
    tr,va,te=[fault_masks[s] for s in SPLITS]
    model=pipe(RandomForestClassifier(n_estimators=180,max_depth=13,min_samples_leaf=4,
                                     class_weight='balanced_subsample',n_jobs=N_JOBS,random_state=SEED))
    model.fit(X.loc[tr],y[tr])
    vp=model.predict_proba(X.loc[va])[:,1]
    # A single validation fault episode is too weak to justify a tuned operating threshold.
    threshold=.5
    tp=model.predict_proba(X.loc[te])[:,1]
    results['fault']={'selected_model':'random_forest','deployment_status':'experimental only; not accepted for fault detection','threshold_policy':'fixed 0.5 (no threshold tuning on one validation episode)',
                      'validation':classification(y[va],vp,threshold),'test':classification(y[te],tp,threshold),
                      'test_all_normal_accuracy':float(1-y[te].mean()),
                      'test_fault_types':d.loc[te & y.eq(1),'fault_type'].value_counts().to_dict(),
                      'validation_fault_types':d.loc[va & y.eq(1),'fault_type'].value_counts().to_dict(),
                      'feature_count':len(cols),'score_note':'Uncalibrated classifier score, not a probability of real AC failure'}
    joblib.dump({'pipeline':model,'features':cols,'model_name':'random_forest',
                 'background':X.loc[tr].sample(n=48,random_state=SEED),'threshold':threshold,
                 'provenance':results['data_provenance']},ROOT/'models/fault.joblib',compress=3)
    pd.DataFrame({'timestamp':X.index[te].tz_convert('Asia/Kolkata').astype(str),'actual':y[te].to_numpy(),
                  'fault_type':d.loc[te,'fault_type'].to_numpy(),'score':tp,'flag':(tp>=threshold).astype(int)
                  }).to_csv(ROOT/'reports/fault_test_predictions.csv',index=False)
    transform=model[:-1]
    for s,mask in fault_masks.items():
        ready=pd.DataFrame(transform.transform(X.loc[mask]),columns=transform.get_feature_names_out(cols))
        ready.insert(0,'timestamp',X.index[mask].tz_convert('Asia/Kolkata').astype(str))
        ready['fault_label']=y[mask].to_numpy()
        ready.to_csv(ROOT/'processed'/f'fault_{s}_ready.csv',index=False,float_format='%.6f')
    (ROOT/'reports/metrics.json').write_text(json.dumps(results,indent=2))
    chart(results)
    print(json.dumps(results,indent=2),flush=True)

def chart(results):
    fig,axes=plt.subplots(2,2,figsize=(13,8),layout='constrained')
    fig.suptitle('ClimateSense | held-out synthetic dataset evaluation',fontsize=16,fontweight='bold')
    for ax, key, title in zip(axes[0],['forecast_live','forecast_schedule'],['Sensor-only 60-minute forecast','Weather + schedule 60-minute forecast']):
        p=pd.read_csv(ROOT/'reports'/f'{key}_test_predictions.csv')
        t=pd.to_datetime(p.timestamp)
        ax.plot(t,p.actual_c,label='Actual',color='#22334d',linewidth=1.2)
        ax.plot(t,p.predicted_c,label='Predicted',color='#0c9488',linewidth=1,alpha=.9)
        ax.set(title=title,ylabel='Temperature (°C)')
        ax.tick_params(axis='x',rotation=25); ax.legend(loc='upper right',fontsize=8)
    ax=axes[1,0]
    keys=['forecast_live','forecast_schedule']
    pos=np.arange(2); width=.33
    ax.bar(pos-width/2,[results['forecast'][k]['test_persistence']['mae_c'] for k in keys],width,label='Persistence',color='#9aa5b1')
    ax.bar(pos+width/2,[results['forecast'][k]['test']['mae_c'] for k in keys],width,label='Selected model',color='#0c9488')
    ax.set(xticks=pos,xticklabels=['Sensor-only','Schedule-aware'],ylabel='MAE (°C)',title='Forecast error (lower is better)'); ax.legend()
    ax=axes[1,1]; f=results['fault']['test']; m=np.array([[f['tn'],f['fp']],[f['fn'],f['tp']]])
    ax.imshow(np.log1p(m),cmap='Blues')
    for i in range(2):
        for j in range(2): ax.text(j,i,str(m[i,j]),ha='center',va='center',color='white' if m[i,j]>500 else '#102d50',fontsize=18)
    ax.set(xticks=[0,1],yticks=[0,1],xticklabels=['Normal','Fault'],yticklabels=['Normal','Fault'],xlabel='Predicted',ylabel='Actual',title='Fault test confusion matrix (0.5 threshold)')
    fig.savefig(ROOT/'reports/evaluation.png',dpi=150); plt.close(fig)

if __name__=='__main__': main()
