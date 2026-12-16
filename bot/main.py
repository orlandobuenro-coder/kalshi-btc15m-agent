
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




def exit_research(db, client, market, book):
    # Independent matched-entry cohorts; never place orders or alter baseline.
    db.execute("""create table if not exists exit_v1 (
        ticker text,strategy text,scenario text,policy text,side text,
        entry real,fee real,peak real,trigger real,reason text,
        exit_price real,exit_fee real,pnl real,baseline real,
        primary key(ticker,strategy,scenario,policy))""")
    db.commit()
    policies={'stop20':(.20,None,None,None),'stop40':(.40,None,None,None),
              'profit20':(None,.20,None,None),'profit50':(None,.50,None,None),
              'bracket':(.30,.30,None,None),'trail20':(None,None,.20,None),
              'time60':(None,None,None,60)}
    now=time.time()
    # Only enroll still-open entries observed after this experiment starts.
    db.execute('create table if not exists exit_meta (start real)')
    if not db.execute('select 1 from exit_meta').fetchone():
        db.execute('insert into exit_meta values (?)',(now,))
    start=db.execute('select start from exit_meta').fetchone()[0]
    with db:
        for ticker,strategy,scenario,side,cost,fee in db.execute(
            'select ticker,strategy,scenario,side,cost,fee from paper_v1 where qty=1 and result is null and fill_ts>=? and close_ts>?',(start,now)).fetchall():
            for policy in policies:
                db.execute('insert or ignore into exit_v1 values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (ticker,strategy,scenario,policy,side,cost,fee,cost,None,None,None,None,None,None))
        db.execute("""update exit_v1 set baseline=(select p.pnl from paper_v1 p where p.ticker=exit_v1.ticker and p.strategy=exit_v1.strategy and p.scenario=exit_v1.scenario)
            where baseline is null""")
        db.execute("update exit_v1 set pnl=baseline,reason='settlement' where pnl is null and baseline is not null")
    if market:
        ticker=market['ticker']; close=parse_time(market.get('close_time'))
        if close and now<close.timestamp():
            def bids(b,side):
                return sorted(((1-p,q) for p,q in levels(b,'no' if side=='yes' else 'yes')),reverse=True)
            friction={'base':(0,.25),'moderate':(.01,.10),'stress':(.03,.05)}
            with db:
                for strategy,scenario,policy,side,entry,fee,peak,trigger in db.execute(
                    'select strategy,scenario,policy,side,entry,fee,peak,trigger from exit_v1 where ticker=? and pnl is null',(ticker,)).fetchall():
                    ladder=bids(book,side)
                    if not ladder: continue
                    slip,depth=friction[scenario]
                    price=next((p-slip for p,q in ladder if p>slip and q*depth>=1),None)
                    if price is None: continue
                    peak=max(peak,price)
                    db.execute('update exit_v1 set peak=? where ticker=? and strategy=? and scenario=? and policy=?',(peak,ticker,strategy,scenario,policy))
                    stop,profit,trail,seconds=policies[policy]
                    sellfee=math.ceil(.07*price*(1-price)*100)/100
                    ret=(price-sellfee-entry-fee)/(entry+fee)
                    reason=('stop' if stop is not None and ret<=-stop else
                            'profit' if profit is not None and ret>=profit else
                            'trail' if trail is not None and peak>entry and price<=peak*(1-trail) else
                            'time' if seconds is not None and close.timestamp()-now<=seconds else None)
                    if trigger is None and reason:
                        db.execute('update exit_v1 set trigger=?,reason=? where ticker=? and strategy=? and scenario=? and policy=?',(now,reason,ticker,strategy,scenario,policy))
                    elif trigger is not None and now-trigger>=5:
                        # Later observed book, not the trigger quote. Profit exits require target again.
                        if policy.startswith('profit') and ret<profit: continue
                        db.execute('update exit_v1 set exit_price=?,exit_fee=?,pnl=? where ticker=? and strategy=? and scenario=? and policy=?',
                            (price,sellfee,price-sellfee-entry-fee,ticker,strategy,scenario,policy))
    report=db.execute("""select scenario,policy,count(*),sum(case when exit_price is not null then 1 else 0 end),
        sum(case when baseline is not null then pnl else 0 end),sum(baseline),
        sum(case when baseline is not null then 1 else 0 end)
        from exit_v1 group by scenario,policy""").fetchall()
    print(json.dumps({'event':'exit_research','mode':'simulation','cohorts':[dict(zip(('scenario','policy','entries','early_exits','matched_pnl','hold_pnl','matched_settled'),r)) for r in report]}),flush=True)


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


def main(source='demo'):
    production = source == 'production'
    cfg = Config()
    cfg.validate()

    print(
        f"Kalshi BTC 15m {source} observer starting.",
        flush=True
    )
    print("Trading disabled.", flush=True)

    client = ProductionPublicClient() if production else KalshiDemoClient(cfg)

    out = Path("/data/production_observations.jsonl" if production else "/data/observations.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)

    db=sqlite3.connect('/data/production_paper_research.sqlite' if production else '/data/paper_research.sqlite')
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
                exit_research(db,client,market,book if market else {})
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


class ProductionPublicClient:
    def get(self,path,params=None,authenticated=False):
        import re
        if authenticated or not re.fullmatch(r'/markets(?:/KXBTC15M-[A-Za-z0-9-]+(?:/orderbook)?)?',path):
            raise ValueError('Public market reads only')
        with httpx.Client(timeout=15,follow_redirects=False) as client:
            response=client.get('https://external-api.kalshi.com/trade-api/v2'+path,params=params)
            response.raise_for_status()
            return response.json()

if __name__ == "__main__":
    import threading, builtins
    original_print=builtins.print
    def tagged_print(*args,**kwargs):
        if threading.current_thread().name=='production':
            if len(args)==1 and isinstance(args[0],str):
                try:
                    d=json.loads(args[0])
                    if isinstance(d,dict):
                        d['data_source']='production'
                        if d.get('mode')=='demo_local_only': d['mode']='production_paper_only'
                        return original_print(json.dumps(d),**kwargs)
                except ValueError: pass
            return original_print('[production]',*args,**kwargs)
        return original_print(*args,**kwargs)
    builtins.print=tagged_print
    def production_worker():
        while True:
            try: main('production')
            except Exception as e:
                print(json.dumps({'event':'production_worker_error','detail':str(e)}),flush=True)
            time.sleep(60)
    threading.Thread(target=production_worker,name='production',daemon=True).start()
    main()
