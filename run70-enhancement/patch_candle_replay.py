from pathlib import Path
import re

src=Path('tools/scan_button_replay.py').read_text()

# Allow a fixed, historical, non-overlapping test window rather than silently following "now".
old='''    signal_end=archive_end-HORIZON*INTERVAL
    signal_start=signal_end-TEST_DAYS*86400_000
'''
new='''    override=os.environ.get('SIGNAL_END_OVERRIDE_UTC')
    if override:
        parsed=datetime.fromisoformat(override.replace('Z','+00:00'))
        if parsed.tzinfo is None: parsed=parsed.replace(tzinfo=timezone.utc)
        signal_end=int(parsed.timestamp()*1000)
        signal_end=(signal_end//INTERVAL)*INTERVAL
        archive_end=signal_end+HORIZON*INTERVAL
    else:
        signal_end=archive_end-HORIZON*INTERVAL
    signal_start=signal_end-TEST_DAYS*86400_000
'''
assert src.count(old)==1
src=src.replace(old,new)

# Add completed-candle features, calculated only from candles available at the signal timestamp.
old="""    return {'symbol':symbol,'side':side,'entry':last,'stop':stop,'stop_pct':stop_pct,
            'target':target,'checkpoint':cp,'score':max(0.0,min(99.0,score-penalty)),
            'atr_pct':atr_pct,'volume_ratio':volume_ratio,'rsi':r,'votes':votes}
"""
new="""    # Current completed 15m candle and prior 20-candle swing levels (no future data).
    candle_open=float(data['open'][i]); candle_high=float(data['high'][i]); candle_low=float(data['low'][i])
    candle_range=max(candle_high-candle_low,1e-12)
    body_ratio=abs(last-candle_open)/candle_range
    close_location=(last-candle_low)/candle_range
    upper_wick_ratio=(candle_high-max(candle_open,last))/candle_range
    lower_wick_ratio=(min(candle_open,last)-candle_low)/candle_range
    prior20_high=float(np.max(data['high'][i-20:i]))
    prior20_low=float(np.min(data['low'][i-20:i]))
    sweep_up_reject=(candle_high>prior20_high and last<=prior20_high)
    sweep_down_reject=(candle_low<prior20_low and last>=prior20_low)
    sweep_against=(sweep_up_reject if side=='LONG' else sweep_down_reject)
    opposing_wick_ratio=(upper_wick_ratio if side=='LONG' else lower_wick_ratio)
    close_location_ok=(close_location>=0.60 if side=='LONG' else close_location<=0.40)
    candle_direction_ok=(last>candle_open if side=='LONG' else last<candle_open)
    previous_close=float(data['close'][i-1])
    follow_through=(last>previous_close if side=='LONG' else last<previous_close)
    confirmed_swing_break=(last>prior20_high if side=='LONG' else last<prior20_low)
    fake_breakout_score=(2 if sweep_against else 0)
    fake_breakout_score+=int(opposing_wick_ratio>=0.45)
    fake_breakout_score+=int(not close_location_ok)
    fake_breakout_score+=int(not candle_direction_ok)
    fake_breakout_score+=int(not follow_through)
    return {'symbol':symbol,'side':side,'entry':last,'stop':stop,'stop_pct':stop_pct,
            'target':target,'checkpoint':cp,'score':max(0.0,min(99.0,score-penalty)),
            'atr_pct':atr_pct,'volume_ratio':volume_ratio,'rsi':r,'votes':votes,
            'candle_body_ratio':body_ratio,'candle_close_location':close_location,
            'upper_wick_ratio':upper_wick_ratio,'lower_wick_ratio':lower_wick_ratio,
            'opposing_wick_ratio':opposing_wick_ratio,'close_location_ok':close_location_ok,
            'candle_direction_ok':candle_direction_ok,'follow_through':follow_through,
            'sweep_up_reject':sweep_up_reject,'sweep_down_reject':sweep_down_reject,
            'sweep_against_signal':sweep_against,'confirmed_swing_break':confirmed_swing_break,
            'fake_breakout_score':fake_breakout_score}
"""
assert src.count(old)==1
src=src.replace(old,new)

# Replace outcome function with same bracket logic plus post-SL checkpoint recovery tracking.
start=src.index('def outcome(signal, data, i):')
end=src.index('\ndef load_symbol_universe():',start)
outcome='''def outcome(signal, data, i):
    side=signal['side']; entry=signal['entry']; stop=signal['stop']; target=signal['target']; cp=signal['checkpoint']
    n=min(len(data['close'])-1,i+HORIZON)
    cp_before=False; target_before=False; sl_first=False; collision=False
    recovery_fields={f'recovery_{name}':False for name in ('15m','45m','1h','4h','24h','168h')}
    recovery_bars={'15m':1,'45m':3,'1h':4,'4h':16,'24h':96,'168h':HORIZON}
    if n-i < HORIZON or np.any(np.diff(data['times'][i:n+1])!=INTERVAL):
        return {'cp_before_sl':False,'target_before_sl':False,'sl_first':False,'collision':False,
                'cp_ambiguous':False,'target_ambiguous':False,'first_event':'INCOMPLETE_DATA',
                'bars_observed':max(0,n-i),'sl_hit_bar_offset':None,**recovery_fields}
    cp_amb=False; target_amb=False; first_event='TIMEOUT'; sl_hit_index=None
    for j in range(i+1,n+1):
        o=float(data['open'][j]); h=float(data['high'][j]); lo=float(data['low'][j])
        if side=='LONG':
            op_stop=o<=stop; op_cp=o>=cp; op_target=o>=target
            stop_hit=op_stop or lo<=stop; cp_hit=op_cp or h>=cp; target_hit=op_target or h>=target
        else:
            op_stop=o>=stop; op_cp=o<=cp; op_target=o<=target
            stop_hit=op_stop or h>=stop; cp_hit=op_cp or lo<=cp; target_hit=op_target or lo<=target
        if op_target:
            target_before=True; cp_before=True; first_event='TARGET_FIRST'; break
        if op_stop:
            sl_first=True; first_event='SL_FIRST'; sl_hit_index=j; break
        if op_cp: cp_before=True
        if stop_hit and cp_hit and not op_cp:
            cp_amb=True; collision=True
        elif cp_hit:
            cp_before=True
        if stop_hit and target_hit:
            target_amb=True; collision=True; first_event='AMBIGUOUS'; break
        if target_hit:
            target_before=True; cp_before=True; first_event='TARGET_FIRST'; break
        if stop_hit:
            if cp_amb:
                first_event='AMBIGUOUS'
            else:
                sl_first=True; first_event='SL_FIRST'; sl_hit_index=j
            break
    # Count recovery only on candles strictly AFTER the SL-touch candle; order inside that candle is unknown.
    if sl_hit_index is not None:
        for name,window in recovery_bars.items():
            stop_at=min(n,sl_hit_index+window)
            for k in range(sl_hit_index+1,stop_at+1):
                h=float(data['high'][k]); lo=float(data['low'][k])
                if (side=='LONG' and h>=cp) or (side=='SHORT' and lo<=cp):
                    recovery_fields[f'recovery_{name}']=True
                    break
    return {'cp_before_sl':cp_before,'target_before_sl':target_before,'sl_first':sl_first,
            'collision':collision,'cp_ambiguous':cp_amb,'target_ambiguous':target_amb,
            'first_event':first_event,'bars_observed':n-i,
            'sl_hit_bar_offset':(sl_hit_index-i if sl_hit_index is not None else None),**recovery_fields}
'''
src=src[:start]+outcome+src[end:]

# Persist feature fields with signal rows.
old="""                          'rsi':s['rsi'],'direction_votes':s['votes'],**oc})
"""
new="""                          'rsi':s['rsi'],'direction_votes':s['votes'],
                          'candle_body_ratio':s['candle_body_ratio'],'candle_close_location':s['candle_close_location'],
                          'upper_wick_ratio':s['upper_wick_ratio'],'lower_wick_ratio':s['lower_wick_ratio'],
                          'opposing_wick_ratio':s['opposing_wick_ratio'],'close_location_ok':s['close_location_ok'],
                          'candle_direction_ok':s['candle_direction_ok'],'follow_through':s['follow_through'],
                          'sweep_up_reject':s['sweep_up_reject'],'sweep_down_reject':s['sweep_down_reject'],
                          'sweep_against_signal':s['sweep_against_signal'],'confirmed_swing_break':s['confirmed_swing_break'],
                          'fake_breakout_score':s['fake_breakout_score'],**oc})
"""
assert src.count(old)==1
src=src.replace(old,new)

# Add deterministic strategy comparison after original replay CSVs are saved.
needle="""    with (OUT/'scan_samples.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(samples[0].keys())); w.writeheader(); w.writerows(samples)
    n=len(picks)
"""
insert="""    with (OUT/'scan_samples.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(samples[0].keys())); w.writeheader(); w.writerows(samples)

    # Three chronological slices with a 7-day purge gap to prevent outcome-window overlap.
    import pandas as pd
    frame=pd.DataFrame(picks)
    frame['signal_time']=pd.to_datetime(frame['time_utc'],utc=True)
    duration=signal_end-signal_start
    cut1=signal_start+int(duration*0.60)
    cut2=signal_start+int(duration*0.80)
    purge_ms=HORIZON*INTERVAL
    def assign_split(tms):
        ms=int(tms.timestamp()*1000)
        if ms < cut1-purge_ms: return 'train'
        if cut1 <= ms < cut2-purge_ms: return 'validation'
        if ms >= cut2: return 'test'
        return 'purge'
    frame['split']=frame['signal_time'].map(assign_split)
    frame['complete']=frame['first_event'].ne('INCOMPLETE_DATA')
    strategies={
        'BASELINE_ALL':lambda x: pd.Series(True,index=x.index),
        'SWEEP_RECLAIM_BLOCK':lambda x: ~x['sweep_against_signal'].astype(bool),
        'CANDLE_SCORE_LT_2':lambda x: x['fake_breakout_score'].astype(int)<2,
        'CANDLE_SCORE_LT_3':lambda x: x['fake_breakout_score'].astype(int)<3,
        'CLOSE_CONFIRMATION':lambda x: (~x['sweep_against_signal'].astype(bool)) & x['close_location_ok'].astype(bool) & x['candle_direction_ok'].astype(bool),
        'STRONG_CONFIRMATION':lambda x: (~x['sweep_against_signal'].astype(bool)) & x['close_location_ok'].astype(bool) & x['candle_direction_ok'].astype(bool) & x['follow_through'].astype(bool) & (x['opposing_wick_ratio'].astype(float)<0.45),
    }
    metric_rows=[]
    for split_name in ('train','validation','test'):
        base_rows=frame[(frame['split']==split_name)&frame['complete']]
        base_n=len(base_rows)
        for strategy_name,selector in strategies.items():
            chosen=frame[(frame['split']==split_name)&frame['complete']]
            chosen=chosen[selector(chosen)]
            z=len(chosen)
            def rate(col): return float(chosen[col].astype(bool).mean()*100.0) if z else 0.0
            # Only true failed signals: SL touched before the original +0.30% checkpoint.\n            sl_rows=chosen[chosen['sl_first'].astype(bool) & ~chosen['cp_before_sl'].astype(bool)]
            metric_rows.append({
                'split':split_name,'strategy':strategy_name,'signals':z,
                'retained_pct':(z/base_n*100.0 if base_n else 0.0),
                'checkpoint_0_30_before_sl_pct':rate('cp_before_sl'),
                'target_0_70_first_pct':rate('target_before_sl'),
                'sl_first_pct':rate('sl_first'),'same_candle_ambiguous_pct':rate('collision'),
                'recovery_0_30_after_sl_15m_pct':float(sl_rows['recovery_15m'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,
                'recovery_0_30_after_sl_45m_pct':float(sl_rows['recovery_45m'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,
                'recovery_0_30_after_sl_1h_pct':float(sl_rows['recovery_1h'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,
                'recovery_0_30_after_sl_4h_pct':float(sl_rows['recovery_4h'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,
                'recovery_0_30_after_sl_24h_pct':float(sl_rows['recovery_24h'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,
                'recovery_0_30_after_sl_168h_pct':float(sl_rows['recovery_168h'].astype(bool).mean()*100.0) if len(sl_rows) else 0.0,\n                'sl_before_checkpoint_count':len(sl_rows),
            })
    pd.DataFrame(metric_rows).to_csv(OUT/'false_breakout_strategy_metrics.csv',index=False)
    frame.drop(columns=['signal_time']).to_csv(OUT/'false_breakout_signal_ledger.csv',index=False)
    n=len(picks)
"""
assert src.count(needle)==1
src=src.replace(needle,insert)

# Add strategy report and the new recovery columns to the main report.
needle="""    print((OUT/'report.md').read_text(),flush=True)
"""
insert="""    strategy_frame=pd.DataFrame(metric_rows)
    strategy_lines=['# SPLED RUN70 candle-structure false-breakout research','',
      f'- Window: {datetime.fromtimestamp(signal_start/1000,timezone.utc).isoformat()} to {datetime.fromtimestamp(signal_end/1000,timezone.utc).isoformat()}',
      f'- Outcome horizon: {FORWARD_DAYS*24} hours; fixed 1.50% stop; +0.30% checkpoint; +0.70% target.',
      f'- Signal rows: {len(frame)}; complete outcomes: {int(frame.complete.sum())}; minimum signal threshold: 400.',
      '- Candle features use only the signal-time completed 15m candle and the preceding 20 completed candles. No future candles are used for feature calculation.',
      '- Splits: train first 60%, validation next 20%, final test last 20%, with 7-day purge gaps between splits.',
      '- Recovery means the +0.30% checkpoint from the original entry is touched on a candle strictly after the SL-touch candle; same-SL-candle ordering is excluded.',
      '', '| Split | Strategy | Signals | Retained | +0.30% before SL | Target first | SL first | Ambiguous | SL→+0.30% in 1h | SL→+0.30% in 24h |',
      '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for row in metric_rows:
      strategy_lines.append(f"| {row['split']} | {row['strategy']} | {row['signals']} | {row['retained_pct']:.1f}% | {row['checkpoint_0_30_before_sl_pct']:.2f}% | {row['target_0_70_first_pct']:.2f}% | {row['sl_first_pct']:.2f}% | {row['same_candle_ambiguous_pct']:.2f}% | {row['recovery_0_30_after_sl_1h_pct']:.2f}% | {row['recovery_0_30_after_sl_24h_pct']:.2f}% |")
    strategy_lines += ['', '## Interpretation rules', '',
      '- A guard is not considered successful merely because it rejects more signals. Prefer a material SL-first reduction on both validation and final test while retaining enough signals and preserving +0.30% checkpoint performance.',
      '- The final test split must not be used to choose thresholds. If no candidate passes on train and validation, do not promote a filter.',
      '- These are 15m bar OHLC simulations, not tick-level fills; fees, funding, slippage, and actual PaperEngine execution are not modelled.',
      '- The reference-symbol universe is survivorship-biased to a Binance public-data symbol list published in November 2026.']
    (OUT/'false_breakout_report.md').write_text('\\n'.join(strategy_lines)+'\\n')
    print((OUT/'report.md').read_text(),flush=True)
    print((OUT/'false_breakout_report.md').read_text(),flush=True)
"""
assert src.count(needle)==1
src=src.replace(needle,insert)

Path('tools/scan_button_replay_candle_guard.py').write_text(src)
print('patched_lines',len(src.splitlines()))
