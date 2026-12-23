#!/usr/bin/env python3
import json, os, re, sys

OWNER='azumag'
OWNER_ID='9018513'
# The owner's Devin GitHub App merges reviewed PRs to protected main. Those
# merges must deploy like owner pushes (owner decision 2026-12-05), but the
# app identity is trusted only for the fixed push deploy path: manual
# workflow_dispatch operations stay owner-only.
MERGE_BOT='devin-ai-integration[bot]'
MERGE_BOT_ID='158243242'
REPOSITORY='azumag/docich'
REPOSITORY_ID='1327276249'
WORKFLOW='.github/workflows/vm-operations.yml'
OPS={'deploy','exec','configure_jev','disable_jev','configure_jev_route_direct','configure_jev_route_vercel',
     'configure_jev_route_clef','configure_jev_route_clef_reuse',
     'disable_jev_route','status','bootstrap','diagnostics','probe_projection_blob_state','cpu_profile','audio_gap_measure','reclaim','rebaseline','market_paper','paper_ai_canary','paper_ai_enable','paper_ai_disable',
     'restart_chat_kick_workers','restart_webui',
     'recover_soren_game','recover_soren_round','repair_soren_duplicate_game_record','configure_soren_improve_model_chain','configure_soren_wildcard_parallel','recover_bgm_mute','recover_hanjuku_projection',
     'release_soren_loop_pause','recover_soren_yield','browser_profile_reclaim','restart_hanjuku_agent','restart_soren_bridge',
     'probe_image_model','configure_comment_screen','disable_comment_screen'}
TARGETS={'preview','production'}
REF_RE=re.compile(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,199}\Z')
SHA_RE=re.compile(r'[0-9a-f]{40}\Z')

def fail(msg):
    print(msg, file=sys.stderr); raise SystemExit(1)

def main():
    env=os.environ
    repo=env.get('GITHUB_REPOSITORY','')
    repo_private=env.get('GITHUB_REPOSITORY_PRIVATE','').lower()
    if repo_private not in {'true','false'}:
        fail('invalid repository visibility context')
    event=env.get('GITHUB_EVENT_NAME')
    owner_actor=(env.get('GITHUB_ACTOR')==OWNER
                 and env.get('GITHUB_ACTOR_ID')==OWNER_ID
                 and env.get('GITHUB_TRIGGERING_ACTOR')==OWNER)
    merge_bot_push=(event=='push'
                    and env.get('GITHUB_ACTOR')==MERGE_BOT
                    and env.get('GITHUB_ACTOR_ID')==MERGE_BOT_ID
                    and env.get('GITHUB_TRIGGERING_ACTOR')==MERGE_BOT)
    checks=[
        repo==REPOSITORY,
        env.get('GITHUB_REPOSITORY_ID')==REPOSITORY_ID,
        env.get('GITHUB_REPOSITORY_OWNER')==OWNER,
        env.get('GITHUB_REPOSITORY_OWNER_ID')==OWNER_ID,
        owner_actor or merge_bot_push,
        env.get('GITHUB_REF')=='refs/heads/main',
        env.get('GITHUB_WORKFLOW_REF')==f'{repo}/{WORKFLOW}@refs/heads/main',
    ]
    if not all(checks): fail('VM Actions authorization denied')
    sha=env.get('GITHUB_SHA','')
    if not SHA_RE.fullmatch(sha): fail('invalid workflow SHA')
    if event=='push':
        result={'operation':'deploy','target':'production','ref':sha,'confirm':'production'}
    elif event=='workflow_dispatch':
        op=env.get('INPUT_OPERATION','')
        target=env.get('INPUT_TARGET','')
        ref=env.get('INPUT_REF') or 'main'
        confirm=env.get('INPUT_CONFIRM','')
        if op not in OPS or target not in TARGETS: fail('unsupported operation or target')
        if not REF_RE.fullmatch(ref) or '..' in ref or '//' in ref or ref.startswith('refs/') or ref.endswith(('/', '.lock')):
            fail('invalid ref')
        if repo_private == 'false' and op == 'exec':
            fail('arbitrary VM exec is disabled when the repository is public')
        if op=='bootstrap' and target!='production': fail('bootstrap is production-only')
        if op=='diagnostics' and target!='production': fail('diagnostics is production-only')
        if op=='probe_projection_blob_state' and (target!='production' or ref!='main'):
            fail('probe_projection_blob_state requires production/main')
        if op=='cpu_profile' and (target!='production' or ref!='main'):
            fail('cpu_profile requires production/main')
        if op=='audio_gap_measure' and (target!='production' or ref!='main'):
            fail('audio_gap_measure requires production/main')
        if op=='reclaim' and target!='production': fail('reclaim is production-only')
        if op=='reclaim' and ref!='main': fail('reclaim must run from main')
        if op=='rebaseline' and target!='production': fail('rebaseline is production-only')
        if op=='rebaseline' and ref!='main': fail('rebaseline must run from main')
        if op=='market_paper' and target!='production': fail('market_paper is production-only')
        if op=='market_paper' and ref!='main': fail('market_paper must run from main')
        if op=='paper_ai_canary' and target!='production': fail('paper_ai_canary is production-only')
        if op=='paper_ai_canary' and ref!='main': fail('paper_ai_canary must run from main')
        if op in {'paper_ai_enable','paper_ai_disable'}:
            if target!='production': fail(f'{op} is production-only')
            if ref!='main': fail(f'{op} must run from main')
        if op=='restart_webui' and target!='production': fail('restart_webui is production-only')
        if op=='restart_webui' and ref!='main': fail('restart_webui must run from main')
        if op=='restart_chat_kick_workers' and target!='production': fail('restart_chat_kick_workers is production-only')
        if op=='restart_chat_kick_workers' and ref!='main': fail('restart_chat_kick_workers must run from main')
        if op in {'probe_image_model','configure_comment_screen','disable_comment_screen'}:
            if target!='production': fail(f'{op} is production-only')
            if ref!='main': fail(f'{op} must run from main')
        if op=='configure_comment_screen':
            if env.get('INPUT_IMAGE_AGENT','') not in {
                    'opencode-go-api:muse-ember-1.1','openrouter-api:openai/gpt-4.1-nano'}:
                fail('invalid image agent')
        if op=='recover_soren_game' and target!='production': fail('recover_soren_game is production-only')
        if op=='recover_soren_game' and ref!='main': fail('recover_soren_game must run from main')
        if op=='recover_soren_round' and (target!='production' or ref!='main'):
            fail('recover_soren_round requires production/main')
        if op=='repair_soren_duplicate_game_record' and (target!='production' or ref!='main'):
            fail('repair_soren_duplicate_game_record requires production/main')
        if op=='configure_soren_improve_model_chain' and (target!='production' or ref!='main'):
            fail('configure_soren_improve_model_chain requires production/main')
        if op=='configure_soren_wildcard_parallel' and (target!='production' or ref!='main'):
            fail('configure_soren_wildcard_parallel requires production/main')
        if op=='recover_hanjuku_projection' and (target!='production' or ref!='main'):
            fail('recover_hanjuku_projection requires production/main')
        if op=='recover_bgm_mute' and (target!='production' or ref!='main'):
            fail('recover_bgm_mute requires production/main')
        if op=='release_soren_loop_pause' and (target!='production' or ref!='main'):
            fail('release_soren_loop_pause requires production/main')
        if op=='recover_soren_yield' and (target!='production' or ref!='main'):
            fail('recover_soren_yield requires production/main')
        if op=='restart_hanjuku_agent' and (target!='production' or ref!='main'):
            fail('restart_hanjuku_agent requires production/main')
        if op=='restart_soren_bridge' and (target!='production' or ref!='main'):
            fail('restart_soren_bridge requires production/main')
        # browser_profile_reclaim is wired for phase 1 only (read-only
        # dry-run plan); like diagnostics it needs owner gating but no
        # separate production confirmation.
        if op=='browser_profile_reclaim' and (target!='production' or ref!='main'):
            fail('browser_profile_reclaim requires production/main')
        if op=='configure_jev' and target!='production': fail('configure_jev is production-only')
        if op=='configure_jev' and ref!='main': fail('configure_jev must run from main')
        if op=='disable_jev' and target!='production': fail('disable_jev is production-only')
        if op=='disable_jev' and ref!='main': fail('disable_jev must run from main')
        if op in {'configure_jev_route_direct','configure_jev_route_vercel','configure_jev_route_clef',
                  'configure_jev_route_clef_reuse','disable_jev_route'}:
            if target!='production': fail(f'{op} is production-only')
            if ref!='main': fail(f'{op} must run from main')
        if target=='production' and op in {'exec','configure_jev','disable_jev','configure_jev_route_direct',
                                            'configure_jev_route_vercel','configure_jev_route_clef',
                                            'configure_jev_route_clef_reuse','disable_jev_route','bootstrap',
                                            'reclaim','rebaseline','market_paper','paper_ai_canary','paper_ai_enable','paper_ai_disable','restart_webui',
                                            'restart_chat_kick_workers',
                                            'recover_soren_game','recover_soren_round','repair_soren_duplicate_game_record','configure_soren_improve_model_chain','configure_soren_wildcard_parallel','recover_bgm_mute','recover_hanjuku_projection',
                                            'release_soren_loop_pause','recover_soren_yield','restart_hanjuku_agent','restart_soren_bridge','probe_projection_blob_state',
                                            'probe_image_model','configure_comment_screen','disable_comment_screen'} and confirm!='production':
            fail('production confirmation required')
        # diagnostics, cpu_profile and audio_gap_measure are bounded read-only
        # operations, so they
        # need owner-only gating (above) but no separate confirmation.
        if op=='deploy' and target=='production' and ref!='main': fail('production deploy must use main')
        result={'operation':op,'target':target,'ref':ref,'confirm':confirm}
    else:
        fail('unsupported event')
    if env.get('GITHUB_OUTPUT'):
        with open(env['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
            for key in ('operation','target','ref'):
                out.write(f'{key}={result[key]}\n')
    print(json.dumps(result, separators=(',',':')))

if __name__=='__main__': main()
