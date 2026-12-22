// Optional isolated, real PostgreSQL (PGlite) integration test. No network/db credentials.
// Run from a scratch directory containing @electric-sql/pglite@0.6.4:
// node christmas_postgres_audit.mjs /absolute/path/to/repo
import { PGlite } from '@electric-sql/pglite';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
const root = process.argv[2] || process.cwd();
const read = name => readFileSync(join(root,'db',name),'utf8');
const db = new PGlite();
const one = async (sql, args=[]) => (await db.query(sql,args)).rows[0];
const query = async (sql,args=[]) => db.query(sql,args);
let checks=0;
const check = (message, result) => {assert.ok(result,message); console.log('PASS',++checks,message)};
async function rejects(message, sql, params=[]) {
  await assert.rejects(query(sql,params)); console.log('PASS',++checks,message);
}
try {
  await db.exec("CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role BYPASSRLS;");
  // Core schema is the actual repo foundation. gen_random_uuid is built in on
  // modern PG; the PGlite distribution does not ship pgcrypto.
  await db.exec(read('001_gate1_foundation.sql').replace('create extension if not exists pgcrypto;',''));
  await db.exec("ALTER TABLE pickem.players ADD COLUMN account_status text NOT NULL DEFAULT 'approved';");
  await db.exec(read('018_turkey_bowl.sql'));
  const t = (await one("SELECT id FROM pickem.special_events WHERE event_type='turkey_bowl'")).id;
  const people=[];
  for (let i=0;i<4;i++) people.push((await one("INSERT INTO pickem.players(nickname,nickname_key,emoji,pin_salt,pin_hash,account_status) VALUES($1,$1,'🏈','test','test',$2) RETURNING id",['Test '+i,i===3?'pending':'approved'])).id);
  await query("INSERT INTO pickem.special_results(event_id,season,nfl_week,player_id,nickname_snapshot,emoji_snapshot,weekly_score,finish_rank,season_points,is_champion,finalized_at) VALUES($1,2026,12,$2,'Turkey Winner','🏈',100,1,12,true,now())",[t,people[0]]);
  const before=await one("SELECT id,weekly_score,finish_rank,season_points FROM pickem.special_results WHERE event_id=$1",[t]);
  await db.exec(read('019_christmas_bowl.sql')); await db.exec(read('019_christmas_bowl.sql'));
  const ev=(await one("SELECT id FROM pickem.special_events WHERE event_type='christmas_bowl'")).id;
  check('migration replay creates exactly two events',(await one("SELECT count(*)::int AS n FROM pickem.special_events")).n===2);
  check('migration preserves original Turkey award',JSON.stringify(before)===JSON.stringify(await one("SELECT id,weekly_score,finish_rank,season_points FROM pickem.special_results WHERE event_id=$1",[t])));
  check('original award type is Turkey',(await one("SELECT event_type FROM pickem.special_results WHERE event_id=$1",[t])).event_type==='turkey_bowl');
  await db.exec('SET ROLE service_role');
  const pool={};
  for(const pos of ['QB','RB','WR','TE','K']) {
    pool[pos]=[];
    for(let i=0;i<6;i++){
      const id=(await one("INSERT INTO pickem.special_pool(event_id,position,slot_rank,player_name,team_abbr,opponent_abbr,kickoff_at,is_visible,availability_status,score_total) VALUES($1,$2,$3,$4,'GB','CHI',now()+interval '1 day',$5,'HEALTHY',$6) RETURNING id",[ev,pos,i+1,pos+i,i<5,10+i])).id;
      pool[pos].push(id);
    }
  }
  await query("UPDATE pickem.special_events SET opens_at=now()-interval '1 hour',locks_at=now()+interval '1 hour' WHERE id=$1",[ev]);
  const save='SELECT pickem.save_christmas_pick($1,$2,$3,$4)';
  const confirm='SELECT pickem.confirm_christmas_lineup($1,$2)';
  await rejects('unpublished event rejects saves',save,[ev,people[0],'QB',pool.QB[0]]);
  await query("UPDATE pickem.special_events SET published_at=now() WHERE id=$1",[ev]);
  await rejects('pending account cannot save',save,[ev,people[3],'QB',pool.QB[0]]);
  await rejects('wrong position rejected',save,[ev,people[0],'QB',pool.WR[0]]);
  await rejects('hidden player rejected',save,[ev,people[0],'QB',pool.QB[5]]);
  await rejects('Christmas RPC refuses Turkey event',save,[t,people[0],'QB',pool.QB[0]]);
  await query(save,[ev,people[0],'QB',pool.QB[0]]);
  await rejects('partial lineup cannot confirm',confirm,[ev,people[0]]);
  for(const pos of ['RB','WR','TE','K']) await query(save,[ev,people[0],pos,pool[pos][0]]);
  await query(confirm,[ev,people[0]]);
  const lineup=async id=>one('SELECT id,confirmed_at FROM pickem.special_lineups WHERE event_id=$1 AND player_id=$2',[ev,id]);
  check('five picks confirmed',Boolean((await lineup(people[0])).confirmed_at));
  await query(save,[ev,people[0],'QB',pool.QB[0]]);
  check('same starter retry preserves confirmation',Boolean((await lineup(people[0])).confirmed_at));
  await query(save,[ev,people[0],'QB',pool.QB[1]]);
  check('changed starter clears confirmation atomically',(await lineup(people[0])).confirmed_at===null);
  await query(confirm,[ev,people[0]]);
  const l=(await lineup(people[0])).id;
  await rejects('no direct Christmas emergency backup',"UPDATE pickem.special_picks SET emergency_pool_player_id=$1 WHERE lineup_id=$2 AND position='QB'",[pool.QB[2],l]);
  await query('SELECT pickem.promote_special_reserve($1,$2,$3)',[ev,pool.QB[1],pool.QB[5]]);
  check('reserve promotion preserves saved starter',(await one("SELECT pool_player_id FROM pickem.special_picks WHERE lineup_id=$1 AND position='QB'",[l])).pool_player_id===pool.QB[1]);
  for(const pos of ['QB','RB','WR','TE','K']) await query(save,[ev,people[1],pos,pool[pos][2]]);
  await query(save,[ev,people[2],'QB',pool.QB[2]]);
  check('complete second lineup qualifies without confirmation',(await lineup(people[1])).confirmed_at===null);
  const tok1='11111111-1111-4111-8111-111111111111',tok2='22222222-2222-4222-8222-222222222222';
  const claim=async (tok,force)=>one('SELECT pickem.claim_christmas_refresh($1,$2,$3) AS ok',[ev,tok,force]);
  check('worker acquires lease',(await claim(tok1,false)).ok);
  check('even forced second worker cannot overlap',!(await claim(tok2,true)).ok);
  await query('SELECT pickem.release_christmas_refresh($1,$2)',[ev,tok2]);
  check('wrong token cannot release lease',!(await claim(tok2,true)).ok);
  await query('SELECT pickem.release_christmas_refresh($1,$2)',[ev,tok1]);
  check('recent refresh is throttled',!(await claim(tok2,false)).ok);
  check('manual retry after release works',(await claim(tok2,true)).ok);
  await query('SELECT pickem.release_christmas_refresh($1,$2)',[ev,tok2]);
  const row=(player_id,weekly_score,finish_rank,season_points)=>({player_id,weekly_score,finish_rank,season_points,is_champion:finish_rank===1,nickname_snapshot:'Audit',emoji_snapshot:'🏈'});
  const awards=[row(people[1],60,1,12),row(people[0],51,2,9)];
  const archive='SELECT pickem.archive_christmas_results($1,$2::jsonb)';
  await rejects('premature archive rejected',archive,[ev,JSON.stringify(awards)]);
  // Move local simulation to the day after the event, using relative date
  // rather than relying on machine clock. No live/production DB is involved.
  await query("UPDATE pickem.special_events SET opens_at=now()-interval '3 days',locks_at=now()-interval '2 days',game_date=current_date-2 WHERE id=$1",[ev]);
  await rejects('post-lock save rejected',save,[ev,people[0],'RB',pool.RB[2]]);
  await rejects('post-lock confirmation rejected',confirm,[ev,people[0]]);
  await rejects('post-lock direct delete rejected',"DELETE FROM pickem.special_picks WHERE lineup_id=$1 AND position='QB'",[l]);
  await rejects('post-lock promotion rejected','SELECT pickem.promote_special_reserve($1,$2,$3)',[ev,pool.QB[0],pool.QB[1]]);
  for(let i=0;i<3;i++)await query("INSERT INTO pickem.special_games(event_id,provider_event_id,home_team,away_team,kickoff_at,game_status,completed) VALUES($1,$2,'CHI','GB',now()-interval '2 days','FINAL',true)",[ev,String(i+1)]);
  await rejects('final games without final pool scores cannot archive',archive,[ev,JSON.stringify(awards)]);
  await query("UPDATE pickem.special_pool SET score_status='FINAL',score_updated_at=now() WHERE event_id=$1",[ev]);
  await rejects('foreign/partial player substituted in award rejected',archive,[ev,JSON.stringify([awards[0],row(people[2],51,2,9)])]);
  await rejects('incorrect points rejected',archive,[ev,JSON.stringify([awards[0],row(people[0],52,2,9)])]);
  await query(archive,[ev,JSON.stringify(awards)]);
  check('two complete players archived; partial excluded',(await one('SELECT count(*)::int AS n FROM pickem.special_results WHERE event_id=$1',[ev])).n===2);
  check('finalization timestamp published atomically',Boolean((await one('SELECT finalized_at FROM pickem.special_events WHERE id=$1',[ev])).finalized_at));
  await query(archive,[ev,JSON.stringify(awards)]);
  check('idempotent archive preserves exact total season awards',(await one('SELECT sum(season_points)::int AS n FROM pickem.special_results')).n===33);
  const correct='SELECT pickem.correct_christmas_score($1,$2,$3,$4,$5::jsonb)';
  await rejects('invalid corrected award snapshot rolls back score',correct,[ev,pool.QB[1],30,'Test repair',JSON.stringify(awards)]);
  check('failed correction left original pool untouched',(await one('SELECT manual_score_override FROM pickem.special_pool WHERE id=$1',[pool.QB[1]])).manual_score_override===null);
  await query(correct,[ev,pool.QB[1],30,'Test repair',JSON.stringify([row(people[0],70,1,12),row(people[1],60,2,9)])]);
  check('valid correction atomically changes champion',(await one('SELECT player_id FROM pickem.special_results WHERE event_id=$1 AND is_champion',[ev])).player_id===people[0]);
  check('Turkey archive still unchanged',JSON.stringify(before)===JSON.stringify(await one("SELECT id,weekly_score,finish_rank,season_points FROM pickem.special_results WHERE event_id=$1",[t])));
  await db.exec('RESET ROLE; SET ROLE anon');
  await rejects('anonymous cannot read private picks','SELECT * FROM pickem.special_picks');
  await rejects('anonymous cannot execute save RPC',save,[ev,people[0],'RB',pool.RB[0]]);
  await db.exec('RESET ROLE; SET ROLE authenticated');
  await rejects('authenticated cannot read private lineups','SELECT * FROM pickem.special_lineups');
  await rejects('authenticated cannot archive','SELECT pickem.archive_christmas_results($1,$2::jsonb)',[ev,'[]']);
  console.log('POSTGRES AUDIT PASSED', checks);
} finally { await db.close(); }
