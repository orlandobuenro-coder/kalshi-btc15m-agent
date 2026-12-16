
import json
import time
import httpx
from pathlib import Path
from datetime import datetime, timezone

from .config import Config
from .client import KalshiDemoClient
from .market import discover_open_btc15m, get_orderbook, snapshot



import sqlite3
import math
from .market import parse_time

def levels(book, side):
    opposite = 'no' if side == 'yes' else 'yes'
    for key in ('orderbook_fp','orderbook'):
        data=book.get(key) or {}
        raw=data.get(opposite+'_dollars')
        scale=1
        if raw is None:
            raw=data.get(opposite)
            scale=100
        if raw is not None:
            return sorted((1-float(p)/scale,float(q)) for p,q in raw if 0<float(p)/scale<1 and float(q)>0)
    return []


import random
import statistics

def adaptive(db, now, market):
    db.execute('create table if not exists adaptive_runs (gen integer primary key, start real, population text, report text)')
    db.commit()
    def fresh():
        return [random.choice(['favorite','contrarian','yes','no']),random.randint(120,850),round(random.uniform(.51,.90),3),round(random.uniform(.15,.95),3)]
    last=db.execute('select gen,start,population from adaptive_runs order by gen desc limit 1').fetchone()
    if not last:
        gen=1; pop=[fresh() for _ in range(100)]
        with db: db.execute('insert into adaptive_runs values (?,?,?,?)',(gen,now.timestamp(),json.dumps(pop),'{}'))
    else:
        gen,start,raw=last; pop=json.loads(raw)
        prefix=f'adaptive_{gen}_%'
        # Count distinct settled markets, not correlated scenario fills.
        count=db.execute("select count(distinct ticker) from paper_v1 where strategy like ? and result is not null",(prefix,)).fetchone()[0]
        if count>=192 and now.timestamp()-start>=72*3600 and not db.execute("select 1 from paper_v1 where strategy like ? and result is null and close_ts<=? limit 1",(prefix,now.timestamp())).fetchone():
            ranked=[]
            for i,g in enumerate(pop):
                rows=db.execute("select pnl,cost+fee from paper_v1 where strategy=? and scenario='stress' and result is not null and qty>0 order by close_ts",(f'adaptive_{gen}_{i}',)).fetchall()
                if len(rows)<40: continue
                vals=[r[0] for r in rows]; mean=statistics.mean(vals)
                lower=mean-2*statistics.stdev(vals)/math.sqrt(len(vals))
                equity=peak=dd=0.
                for v in vals:
                    equity+=v; peak=max(peak,equity); dd=max(dd,peak-equity)
                ranked.append((lower-dd/len(vals),i,mean,len(vals),dd))
            ranked.sort(reverse=True)
            # Never promote an inactive or negative lower-bound candidate.
            elite=[pop[r[1]] for r in ranked if r[0]>0][:20]
            report={'generation':gen,'settled_markets':count,'eligible':len(ranked),'positive_candidates':len(elite),'top':ranked[:5]}
            nextpop=elite[:]
            while elite and len(nextpop)<90:
                a=random.choice(elite); b=random.choice(elite); r=fresh()
                nextpop.append([r[j] if random.random()<.2 else random.choice([a[j],b[j]]) for j in range(4)])
            while len(nextpop)<100: nextpop.append(fresh())
            with db:
                db.execute('update adaptive_runs set report=? where gen=?',(json.dumps(report),gen))
                gen+=1; pop=nextpop
                db.execute('insert into adaptive_runs values (?,?,?,?)',(gen,now.timestamp(),json.dumps(pop),'{}'))
            print(json.dumps({'event':'adaptive_generation','previous':report,'generation':gen}),flush=True)
    start=db.execute('select start from adaptive_runs where gen=?',(gen,)).fetchone()[0]
    # Do not enter a market already underway when the population was selected.
    opened=parse_time(market.get('open_time')) if market else None
    if not opened or opened.timestamp()<start: return []
    return [(f'adaptive_{gen}_{i}',g) for i,g in enumerate(pop)]


def paper_cycle(db, client, market, book):
    now=datetime.now(timezone.utc)
    # Only official finalized outcomes; unresolved positions remain pending.
    pending=db.execute("select distinct ticker from paper_v1 where result is null and close_ts<=? limit 20",(now.timestamp(),)).fetchall()
    for (ticker,) in pending:
        try:
            m=client.get('/markets/'+ticker).get('market',{})
            result=m.get('result')
            if m.get('status') in ('finalized','settled') and result in ('yes','no'):
                with db:
                    db.execute("update paper_v1 set result=?, pnl=case when side=? then qty else 0 end-cost-fee where ticker=? and result is null",(result,result,ticker))
        except httpx.HTTPError as e:
            print(json.dumps({'event':'settlement_retry','ticker':ticker,'error':type(e).__name__}),flush=True)
    population=adaptive(db,now,market)
    if market:
        ticker=market['ticker']; close=parse_time(market.get('close_time'))
        remaining=(close-now).total_seconds() if close else -1
        yes,no=levels(book,'yes'),levels(book,'no')
        if yes and no and yes[0][0]+no[0][0]>=1 and 60<remaining<=900:
            # Fixed benchmark hypotheses, not fitted to outcomes.
            mid=(yes[0][0]+1-no[0][0])/2
            candidates=[]
            for window in (120,300,600,900):
                if remaining>window: continue
                for threshold in (.55,.65,.75):
                    if mid>=threshold or mid<=1-threshold:
                        favorite='yes' if mid>=threshold else 'no'
                        candidates.extend([(f'favorite_{window}_{threshold}',favorite),(f'contrarian_{window}_{threshold}','no' if favorite=='yes' else 'yes')])
                candidates.extend([(f'always_yes_{window}','yes'),(f'always_no_{window}','no')])
            caps={}
            for name,(kind,window,threshold,cap) in population:
                if remaining>window: continue
                if kind in ('favorite','contrarian'):
                    if max(mid,1-mid)<threshold: continue
                    side='yes' if mid>=.5 else 'no'
                    if kind=='contrarian': side='no' if side=='yes' else 'yes'
                else: side=kind
                if (yes if side=='yes' else no)[0][0]>cap: continue
                candidates.append((name,side)); caps[name]=cap
            candidates=[(name,side) for name,side in candidates if not db.execute('select 1 from paper_v1 where ticker=? and strategy=?',(ticker,name)).fetchone()]
            if candidates:
                time.sleep(5)
                fresh=client.get('/markets/'+ticker).get('market',{})
                fresh_book=get_orderbook(client,ticker)
                if fresh.get('status') in ('active','open') and datetime.now(timezone.utc)<close:
                    with db:
                        for name,side in candidates:
                            for scenario,slip,depth in [('base',0,.25),('moderate',.01,.10),('stress',.03,.05)]:
                                qty=0; cost=0.; fee=0.
                                for price,available in levels(fresh_book,side):
                                    px=price+slip
                                    if px>=1 or px>caps.get(name,1): continue
                                    take=min(1-qty,math.floor(available*depth))
                                    if take<=0: continue
                                    qty+=take; cost+=take*px
                                    fee+=math.ceil(.07*take*px*(1-px)*100)/100
                                    if qty>=1: break
                                db.execute('insert or ignore into paper_v1 values (?,?,?,?,?,?,?,?,?,?,?,?)',(ticker,name,scenario,side,qty,cost,fee,close.timestamp(),time.time(),None,None,mid))
    gen=db.execute('select max(gen) from adaptive_runs').fetchone()[0]
    stats=db.execute("select count(distinct ticker),count(distinct case when result is not null then ticker end),sum(case when qty>0 then 1 else 0 end) from paper_v1 where strategy like ?",(f'adaptive_{gen}_%',)).fetchone()
    print(json.dumps({'event':'adaptive_status','generation':gen,'candidates':100,'markets_attempted':stats[0],'settled_markets':stats[1],'scenario_fills':stats[2] or 0,'minimum_settled_markets':192,'minimum_generation_hours':72}),flush=True)
    report=db.execute("select scenario,count(*),sum(case when qty>0 then 1 else 0 end),sum(case when result is not null and qty>0 then 1 else 0 end),sum(pnl),sum(case when result is null then cost+fee else 0 end) from paper_v1 group by scenario").fetchall()
    print(json.dumps({'event':'kalshi_paper_summary','mode':'demo_local_only','scenarios':[dict(zip(('scenario','attempts','fills','settled_fills','realized_pnl','pending_cost'),r)) for r in report]}),flush=True)



def trade_report(db):
    # Read-only reporting; no changes to research state.
    fields='ticker,strategy,scenario,side,qty,cost,fee,close_ts,fill_ts,result,pnl,signal_mid'
    for label,condition in [('winner','pnl>0'),('loser','pnl<0')]:
        row=db.execute(f"select {fields} from paper_v1 where result is not null and qty>0 and {condition} order by close_ts desc, abs(pnl) desc, strategy, scenario limit 1").fetchone()
        if row:
            d=dict(zip(fields.split(','),row))
            d['entry_price']=d['cost']/d['qty']
            d['payout']=d['qty'] if d['side']==d['result'] else 0
            d['return_on_cost']=d['pnl']/(d['cost']+d['fee'])
            d['seconds_remaining']=round(d['close_ts']-d['fill_ts'],1)
            d['entry_utc']=datetime.fromtimestamp(d['fill_ts'],timezone.utc).isoformat()
            if d['strategy'].startswith('adaptive_'):
                _,gen,i=d['strategy'].split('_')
                pop=db.execute('select population from adaptive_runs where gen=?',(int(gen),)).fetchone()
                if pop: d['parameters']=dict(zip(('kind','window_seconds','threshold','price_cap'),json.loads(pop[0])[int(i)]))
            print(json.dumps({'event':'paper_trade_example','mode':'simulation','selection':label,'trade':d}),flush=True)
    for scenario in ('base','moderate','stress'):
        rows=db.execute("""select strategy,count(*),sum(case when pnl>0 then 1 else 0 end),sum(pnl),sum(cost+fee),sum(pnl)/sum(cost+fee) from paper_v1 where scenario=? and result is not null and qty>0 group by strategy having count(*)>=10 order by sum(pnl)/sum(cost+fee) desc,strategy limit 5""",(scenario,)).fetchall()
        print(json.dumps({'event':'paper_leaderboard','mode':'simulation','scenario':scenario,'minimum_settled_fills':10,'ranking':'return_on_cost','leaders':[dict(zip(('strategy','settled_fills','profitable_fills','net_pnl','total_cost','return_on_cost'),r)) for r in rows]}),flush=True)


def main():
    cfg = Config()
    cfg.validate()

    print(
        "Kalshi BTC 15m DEMO observer starting.",
        flush=True
    )
    print("Trading disabled.", flush=True)

    client = KalshiDemoClient(cfg)

    out = Path("/data/observations.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)

    db=sqlite3.connect('/data/paper_research.sqlite')
    db.execute('create table if not exists paper_v1 (ticker text,strategy text,scenario text,side text,qty integer,cost real,fee real,close_ts real,fill_ts real,result text,pnl real,signal_mid real,primary key(ticker,strategy,scenario))')
    db.commit()
    poll_interval = 30
    retry_delay = 30
    max_retry_delay = 300
    consecutive_errors = 0
    next_report=0

    print(f"Storage location: {out}", flush=True)

    while True:
        try:
            market = discover_open_btc15m(client)

            if not market:
                print(
                    "No active BTC market found.",
                    flush=True
                )
            else:
                book = get_orderbook(
                    client, market["ticker"]
                )

                row = snapshot(market, book)

                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")

                print(
                    f"Storage: {out.stat().st_size} bytes saved",
                    flush=True
                )

                print(
                    json.dumps({
                        "market": market.get("ticker"),
                        "status": market.get("status"),
                        "yes_bid": market.get("yes_bid_dollars"),
                        "yes_ask": market.get("yes_ask_dollars"),
                        "no_bid": market.get("no_bid_dollars"),
                        "no_ask": market.get("no_ask_dollars"),
                        "volume": market.get("volume_fp"),
                        "close_time": market.get("close_time")
                    }),
                    flush=True
                )

            try:
                paper_cycle(db,client,market,book if market else {})
            except Exception as e:
                db.rollback()
                print(json.dumps({'event':'paper_error','error':type(e).__name__,'detail':str(e)}),flush=True)

            if time.monotonic()>=next_report:
                try:
                    trade_report(db)
                except Exception as e:
                    print(json.dumps({'event':'report_error','detail':str(e)}),flush=True)
                next_report=time.monotonic()+300

            if consecutive_errors:
                print("Connection recovered.", flush=True)

            consecutive_errors = 0
            retry_delay = 30
            time.sleep(poll_interval)

        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            consecutive_errors += 1

            print(
                f"API error #{consecutive_errors}: {e}",
                flush=True
            )
            print(
                f"Retrying in {retry_delay} seconds.",
                flush=True
            )

            time.sleep(retry_delay)
            retry_delay = min(
                retry_delay * 2, max_retry_delay
            )

        except KeyboardInterrupt:
            print("Observer stopped.", flush=True)
            break

        except Exception as e:
            print(
                f"Unexpected error: {type(e).__name__}: {e}",
                flush=True
            )
            raise


if __name__ == "__main__":
    main()
