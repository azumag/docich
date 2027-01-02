#!/usr/bin/env python3
"""Deterministic browser-game brain for トイレへGO.

The game is an HSP3Dish canvas game.  DevTools injection is not a safe control
path for it: the renderer can starve the page's main thread, and production
input must remain the same X11 key path used by other browser games.  This
brain therefore uses only the screenshot already produced by the browser
adapter plus fixed game rules reviewed from the published HSP source.

Important game invariants used here:

* only a fresh jump-key press starts a jump; collision checks are skipped
  for the whole jump arc, so the brain uses a precise press/release grid;
* horizontal movement remains available during a jump, but vertical movement
  is intentionally blocked by the game while airborne;
* stage 1's fixed toilet is approached from the left; jumping must stop
  and the runner must make one small final lane/x adjustment or the jump
  invulnerability also suppresses the toilet collision;
* stage 2 keeps jump-locking through the 500cm warning because obstacles
  still spawn; once the distance enters the 200cm/100cm finish window the
  brain cancels Shift and Space, then moves Up while the moving toilet
  traverses the runner's lane.

The screenshot classifiers are intentionally narrow fixed-color probes.  They
never store or print image content and are used only to distinguish the
stage-2 cyan window background and the red bottom HUD warning.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
import sys
import tempfile
import time

SPACE_PULSE_HOLD_MS = 20
SPACE_PULSE_GAP_MS = 10
# A thousand pulses is the action-contract maximum, but its nominal forty
# seconds becomes long enough under xdotool/X11 overhead that the adapter can
# treat the bounded process as stuck on a loaded software-rendering host.  The
# game targets a 60fps loop.  Its main loop reads input before collision
# detection, so a fresh Space keydown on the landing frame starts the next
# jump before the collision check; keydowns that arrive while still airborne
# are ignored.  A 30ms pulse period is therefore meaningfully safer than the
# old 40ms grid even though neither can promise exact frame alignment.  Even
# shorter total cycles were not reliable in the earlier live X11 measurement,
# while this 20ms-down/10ms-up grid was.
# Three hundred twenty pulses keep a 9.6 second finite burst.  This stays
# close to the prior ten-second stream while leaving more adapter timing
# grace for the extra xdotool work caused by the denser pulse count.
SPACE_PULSES = 320
SHIFT_HOLD_MS = 100
SHIFT_GAP_MS = 100
SHIFT_PULSES = 35
HORIZONTAL_HOLD_MS = 200
VERTICAL_HOLD_MS = 8000
# A jump arc is 74 game frames.  Under the software renderer observed in
# production-like Xvfb this can take close to four wall-clock seconds, and the
# bottom-to-stage1-toilet climb then needs about two more seconds at 2 internal
# pixels per frame.  A three-second Up burst therefore often expired just before
# the final landing and the runner stayed in the bottom lane.  Eight seconds is
# still bounded, but covers the worst final jump plus the climb.  Overshooting
# upward is safe here: the fixed/moving toilet collision is checked while the
# runner passes through its band, so the input need not stop at an exact lane.
FINISH_UP_HOLD_MS = 8000
# Stage 1 stops spawning new obstacles as soon as the 500cm boss/toilet phase
# starts, but already spawned walkers/cars keep crossing the screen.  Cancelling
# the jump chain immediately leaves the runner grounded while those residual
# obstacles can still overlap the landing frame.  Keep the protective jump chain
# for a bounded grace period first; at the observed software-rendering frame
# rate this lets even the slow residual walker leave the screen before the final
# landing/climb begins.
STAGE1_FINISH_JUMP_CLEAR_S = 10.0
# The stage-1 boss is fixed at x=200 and uses a radius-25 collision probe.
# Once the runner lands right of x=225 the boss cannot collide regardless of
# the shared y position.  Keep the collision-skipping jump chain until the
# runner is safely past that line; cancelling only because a fixed grace had
# elapsed left slow software-rendered runs grounded at x~170 while moving
# toward the toilet.
STAGE1_FINISH_BOSS_SAFE_X = 230.0
# Even if player detection or horizontal input is unhealthy, do not jump-lock
# forever.  This fallback is deliberately much longer than the residual
# obstacle grace: at the slow rate observed in the local end-to-end run,
# x=40 -> x=230 takes roughly twenty-four seconds.
STAGE1_FINISH_MAX_AIRBORNE_S = 35.0
# Enemy probes are exact-fill and cover the whole playfield, but a component
# can be hidden for one frame by sprite overlap or a capture glitch.  Require
# three consecutive player-visible clear readings before shortening the old
# ten-second residual-obstacle grace.  This is intentionally tick-based rather
# than wall-clock based: the software renderer slows wall time much more than
# the brain observation cadence, while three readings still give independent
# captures of the whole playfield.
STAGE1_FINISH_ENEMY_CLEAR_TICKS = 3
# Post-grace horizontal correction happens only after residual obstacles are
# expected to be gone.  A half-second pulse is intentionally longer than the
# normal targeting nudge: software rendering otherwise turns a 100ms key hold
# into only a couple of game frames, making late horizontal correction
# take most of the remaining stamina.
FINISH_HORIZONTAL_HOLD_MS = 200
# Forward distance decreases regardless of the runner's x position.  Once the
# protective jump chain is healthy, obstacle reaction time is therefore not a
# reason to stay left: every obstacle crosses every x position, while collision
# checks are skipped for almost the whole chain.  Stage 1 instead normalizes to
# the fixed toilet x.  That position is already inside the toilet's wide finish
# window and, more importantly, at least 60 logical pixels away from the x=200
# boss whose radius-25 collision caused grounded finish deaths.  Obstacles
# spawn at x=320, so x=260 still begins outside their radius-25 reach.
STAGE1_TOILET_X = 260
STAGE1_NORMAL_X = STAGE1_TOILET_X
# Stage 2's toilet enters from x=320 and moves left.  Use the opposite edge
# there so the finish has the longest possible time budget; the runner can
# migrate left while airborne because horizontal input remains valid during a
# jump.  The moving toilet itself traverses every x position during the finish.
STAGE2_NORMAL_X = 10
# The initial descent is the one normal-play phase that is intentionally
# grounded.  Keep the runner left until that vulnerable descent is complete;
# migration right starts only after the bottom lane and jump chain are ready.
LANE_INIT_X = 10
DISTANCE_FINISH_HAMMING_MAX = 72
# Legacy bitmap digits 3 and 5 are exactly 72 pixels apart.  A threshold-only
# winner can therefore flip to the wrong countdown digit after even one noisy
# red/background pixel.  Requiring a winner margin keeps exact digits usable
# while treating near-ties as unknown digits; an unknown digit is safer because
# the bounded probe-loss fallback only preserves prior movement, whereas a
# false digit 3 irreversibly closes the enemy-crossing window for the attempt.
STAGE2_APPROACH_DIGIT_MIN_MARGIN = 16
# One red digit can be a transient partial-font misread.  Two consecutive
# 250ms observations still leave most of the short 500cm warning window for
# pre-climb while preventing a single noisy frame from switching the held
# vertical stream irreversibly for the attempt.
STAGE2_PRECLIMB_CONFIRM_TICKS = 2
ENTER_PERIOD_S = 2.5
STALE_AFTER_S = 15.0
# A fresh attempt starts at x=10,y=60, but vertical input is ignored for the
# whole jump arc.  If the jump chain starts immediately, the runner can remain
# in that much more dangerous middle lane for the entire attempt.  The start
# of every 7000cm attempt is therefore used as a controlled grounding phase:
# stop Shift/Space, let the runner walk to the bottom lane first, and only then
# restart the protective jump chain.  With Shift off the fastest initial car
# still needs roughly fifty game frames to reach the left side, while the
# y=60 -> y=150 descent needs forty-five.  The Down+S chord below halves that
# exposure; the target is verified from the screenshot instead of wall-clock
# time alone.
LANE_INIT_TARGET_Y = 147.0
# The bottom-lane probe can transiently inherit the final game-over corpse or
# another one-frame skin artifact during the fixed-UI-to-gameplay transition.
# Requiring two target readings plus one second of descent keeps
# the guard tied to the observed state transition instead of a fixed wall-clock
# guess; the maximum below remains only a missing-probe deadlock fallback.
LANE_INIT_READY_TICKS = 2
LANE_INIT_MIN_S = 1.0
LANE_INIT_MAX_S = 5.0
# Title/opening/game-over screens draw the runner sprite at a fixed pos(60,70).
# The exact skin probe quantizes this to approximately x=61,y=69.  Treating
# only that fixed pose as prestart avoids continuing an old Space pulse stream
# into the next attempt, where it would start a jump before the lane descent.
OPENING_PLAYER_X_MIN = 56.0
OPENING_PLAYER_X_MAX = 66.0
OPENING_PLAYER_Y_MIN = 65.0
OPENING_PLAYER_Y_MAX = 75.0
# The first live gameplay frame starts at x=10,y=60.  This pose is distinct
# from the fixed UI sprite above and is especially important when a run dies
# while its distance still has leading digit 6: in that case the digit never
# leaves the 6xxx range, so a digit6 rising edge cannot prove the restart.
GAMEPLAY_START_X_MAX = 22.0
GAMEPLAY_START_Y_MIN = 52.0
GAMEPLAY_START_Y_MAX = 68.0
# A confirmed fixed-UI phase normally reaches the first live gameplay pose in
# a few seconds.  Keep the arm bounded so a missed/corrupted observation cannot
# turn a much later ordinary jump pose into a lane reset.
RESTART_ARM_MAX_S = 12.0
# Enter normally skips the fixed UI screens within a few seconds.  A bounded
# fallback nevertheless releases prestart if both Enter and the leading-digit
# probe fail; a probe regression must never freeze the corner permanently.
PRESTART_MAX_S = 20.0
# A single fixed-pose reading can belong to the title/opening sequence moments
# before the first gameplay frame.  Keep its no-new-stream guard alive briefly
# after the pose disappears: browser/frame capture can lag the first runner
# frame, and without this grace the first normal Space pulse is issued exactly
# in that recognition gap.  The cost of a transient gameplay false positive is
# only suppression of replacement streams; existing bounded streams continue.
OPENING_CANDIDATE_GRACE_S = 2.0
# During the stage-1 boss crossing, horizontal input must not carry the
# runner into x=175..225 while grounded: the boss copies the grounded lane,
# so grounded horizontal movement there is the fatal part.  y<145 is the
# airborne approximation for the bottom lane; lower readings are already close
# to landing, while the bounded xdotool pulse can outlive the sampled
# observation and continue into the first grounded frames.  The toilet collision
# radius is 25, so horizontal control intentionally uses a wide x=250..280
# window instead of tightly centering on x=260.  Tight centering overshoots
# under the sampled input loop and then pulls the runner left back into the boss.
FINISH_APPROACH_HORIZONTAL_HOLD_MS = 150
FINISH_APPROACH_GROUND_SAFE_X = 150.0
FINISH_APPROACH_AIRBORNE_Y = 145.0
FINISH_TOILET_X_MIN = 250.0
FINISH_TOILET_X_MAX = 280.0
STAGE2_CYAN_MIN = 1500
# The stage-2 moving toilet uses toire-enter.png.  Its exact dark fill is
# effectively unique among gameplay sprites and occupies most of the 44x53
# internal sprite, so even a partially occluded fully-entered sprite has far
# more than this exact-color floor in the doubled canvas.
STAGE2_TOILET_MIN = 1000
# At the normal finish the brain keeps the protected jump chain alive until
# the moving toilet is close.  The finish controller now removes Shift for
# survival margin, so the toilet moves at one internal pixel per game frame;
# the older half-duty estimate was about two.  Even under that faster
# conservative estimate the worst post-cancel delay is the rest of one
# 74-frame jump arc plus roughly 35 frames of grounded climbing from the
# bottom lane, or about 218 toilet pixels.  x=250 keeps a
# small margin for the quarter-second observation grid and the collision
# radius instead of relying on a perfectly timed final arc.  Favorable cancel
# timing still leaves only a short ceiling wait.  A bounded time fallback
# remains for screenshots where the sprite probe is unavailable.  Because the
# finish now runs without Shift, the fallback below is twice the old
# accelerated timescale: it protects the jump chain for roughly the same
# toilet travel distance instead of landing almost immediately after activation.
STAGE2_TOILET_CANCEL_X = 250.0
# x=250 is deliberately early: when an enemy is still ahead of the runner,
# the protective jump chain can wait while the finite pre-activation enemy
# population passes left.  Cancellation timing depends on the observed jump
# phase: a descending jump has at most half the 74-frame arc remaining, so it
# can wait until x=180; an ascending/unknown phase can still need almost the
# whole arc and uses the more conservative x=220 boundary.
STAGE2_TOILET_ENEMY_DESCEND_WAIT_X = 180.0
STAGE2_TOILET_ENEMY_ASCEND_WAIT_X = 220.0
STAGE2_JUMP_DESCENT_MIN_DELTA = 2.0
STAGE2_RED_ENEMY_COMPONENT_MIN = 16
STAGE2_RED_ENEMY_MASK_MAX = 4000
# A rendered dark-enemy sprite contains at most a few thousand exact-fill
# pixels.  The cap is several simultaneous sprites, not a transition-wide
# mask; it keeps component labeling bounded without dropping ordinary enemy
# evidence.
STAGE2_TYPED_ENEMY_MASK_MAX = 40000
STAGE2_FINISH_FALLBACK_S = 3.6
# Stage-2 walkers use exact RGB(20,20,20) and cars exact RGB(15,15,15).
# Those fills are not unique over the whole stage-2 screen because the upper
# window strip also uses dark pixels, so enemy probes deliberately scan only
# the lower gameplay band.  Obstacles spawn with y=rnd(130)+20, while the
# bottom-lane collision probe is around my+10=160 and uses radius 25.  A
# top-left enemy y of roughly 136 or more can therefore collide with the
# bottom lane.  Horizontal input remains valid during the collision-skipping
# jump arc: instead of waiting at the left edge for such an enemy to arrive
# on a landing frame, cross it while airborne and stay to its right until it
# leaves the screen.  The target margin is 45px, leaving 20px outside the
# radius-25 collision reach after probe noise.  The trigger distances keep
# roughly 400ms even for the fastest ordinary enemy of each type plus the
# half-duty Shift speed: walkers need 120px, cars 220px.  That margin covers
# the 250ms observation grid; the arrow+WASD chord itself then needs only a
# small fraction of a 74-frame jump arc to cross the 50px danger zone.
STAGE2_ENEMY_DANGER_Y = 132.0
STAGE2_MAN_CROSS_DISTANCE = 120.0
STAGE2_CAR_CROSS_DISTANCE = 220.0
STAGE2_ENEMY_CLEAR_MARGIN = 45.0
# Exact-red sprite regions have a wide type separation in the upstream
# sprites at the rendered scale: the walker's two feet total only a few dozen
# red pixels, while the red-suited fast enemy totals well over one thousand
# even when dark rows split the body into separate components.  The trigger
# zone is entered only after the sprite is fully on screen, so a 100-pixel
# sprite-local red total is enough to treat the fast enemy as a car without
# making the slow walker start its crossing as early as the fast enemy.
STAGE2_RED_CAR_TOTAL_MIN = 100
# Rendered enemy sprites are 90px wide; the extra 20px covers the transparent
# inset between their left edge and the first exact-red fragment.
STAGE2_RED_SPRITE_GROUP_RADIUS_PX = 110
STAGE2_PRECLIMB_RED_WALKER_CROSS_DISTANCE = STAGE2_MAN_CROSS_DISTANCE
STAGE2_PRECLIMB_RED_CAR_CROSS_DISTANCE = STAGE2_CAR_CROSS_DISTANCE
# Pre-climb crossings use a smaller right cap than normal avoidance.  At the
# end of the digit-4 window there are at most about 60 source frames before
# the moving toilet activates; x=125 can return to x=10 in roughly half
# that time with the arrow+WASD chord, leaving input latency margin instead of recreating
# the validated right-edge toilet overshoot.
STAGE2_PRECLIMB_MAX_X = 125.0
# Correct-font production digits separate 3 from 5 by much more than the
# accepted hamming distance.  Live captures match 4, then 3, then 2 exactly
# about one second apart, so a recognized digit 3 is the normal cutoff.  If
# the digit cell is temporarily unreadable, keep a much longer fallback than
# the original two misses: those misses can be ordinary one-frame probe loss
# while the runner is still in the 4xx range.  Twelve quarter-second misses
# are a conservative corruption fallback, not the normal countdown mechanism.
STAGE2_PRECLIMB_DIGIT4_MISSING_LOCK_TICKS = 12
STAGE2_MAN_MIN = 800
STAGE2_CAR_MIN = 300
# Stage-1 enemies use different sprites from stage 2: the walker is the
# yellow-shirt man1/man2 pair and the vehicle is car.png.  Their exact skin
# RGB(255,190,125) and dark-cyan RGB(0,64,64) fills are unique in the stage-1
# playfield: the runner skin is RGB(255,162,117), and neither color occurs in
# the fixed toilet.  Keep the thresholds low because a partly visible residual
# enemy is still useful evidence; the colors themselves, not the count, supply
# the discrimination.
STAGE1_MAN_MIN = 40
STAGE1_CAR_MIN = 40
RED_HUD_MIN = 8
STAGE1_TOILET_MIN = 80
STATE_SCHEMA = 6
# Finish and approach latches are per-attempt state.  Keep the complete key
# sets in one place: the fixed-UI restart path, probe-loss cleanup, and normal
# non-finish play all have to clear exactly the same latches, otherwise an old
# cancel/Up/enemy-counter can leak into the next attempt or suppress its
# replacement stream.
STAGE1_ATTEMPT_STATE_KEYS = (
    "stage1_finish", "stage1_cancel_sent", "stage1_red_last_seen",
    "stage1_finish_since", "stage1_enemy_clear_ticks",
    "stage1_finish_up_fired", "stage1_x_missing_ticks",
)
STAGE2_ATTEMPT_STATE_KEYS = (
    "stage2_finish", "stage2_cancel_sent", "stage2_finish_since",
    "stage2_red_last_seen", "stage2_preclimb", "stage2_preclimb_hits",
    "stage2_preclimb_digit4_seen", "stage2_preclimb_digit4_missing",
    "stage2_preclimb_position_locked", "stage2_player_y_prev",
    "stage2_jump_descending",
)
# The stock Emscripten/HSP shell reserves a small fixed amount of vertical
# space above the bordered canvas even after the loading spinner is hidden.
# On the production 960px-wide app window the canvas content begins 30 CSS pixels
# below the outer browser window top.  The browser adapter can only publish
# window geometry, so this game-specific probe calibration accounts for that
# fixed shell layout here rather than complicating the generic adapter.
HSP_SHELL_TOP_PX = 30
GAME_CANVAS_WIDTH = 640
GAME_CANVAS_HEIGHT = 420
# The capture hook now makes HSP start with an exact 640x420 backing canvas,
# so a fitted reconstruction is the true logical game canvas rather than the
# old inset/squashed GL viewport.  Sprite probes therefore need no horizontal
# compensation.  The production CJK HUD's dark digit core is still slightly
# offset from the original missing-glyph probe origin; the small offsets below
# were measured on the corrected 640x420 canvas and are applied only after
# fitted reconstruction.
FITTED_PROBE_X_SHIFT = 0.0
FITTED_DIGIT_X_SHIFT = 4
FITTED_DIGIT_Y_SHIFT = 9
# The production VM renders the Japanese HUD with the installed CJK font.
# That font is much wider than the missing-glyph boxes used when the first
# digit probes were calibrated, moving the first numeric HUD cell 112 logical
# pixels right.  Keep the legacy cell as a fallback for old unrendered-font
# captures, but probe the production CJK cell as a first-class location.
CJK_DIGIT_X_SHIFT = 112

# Exact red core bitmaps of HUD digits in the fixed HSP canvas font, packed
# as 16 bits per row.  The game scales its internal 320x210 canvas by two, so
# a digit occupies a deterministic 16x23 screenshot cell.  Tiny fixed bitmaps
# are used instead of an OCR dependency: only leading "2" (299-200cm) and
# fallback "1" are needed for the stage-2 finish safety window, and matching
# is confined to the bottom HUD digit cell.
DIGIT1_ROWS = (
    0x0180, 0x0180, 0x1f80, 0x1f80, 0x0780, 0x0780, 0x0780, 0x0780,
    0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780,
    0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780,
)
DIGIT2_ROWS = (
    0x3fc0, 0x3fc0, 0xc030, 0xc030, 0x003c, 0x003c, 0x003c, 0x003c,
    0x003c, 0x0030, 0x0030, 0x00f0, 0x00f0, 0x00c0, 0x00c0, 0x0f00,
    0x0f00, 0x3c00, 0x3c00, 0xf000, 0xf000, 0xfffc, 0xfffc,
)
# Red approach digits use the same fixed HUD cell.  Digit 5/4/3 is the
# bounded early-warning window: the distance turns red at 500cm, while the
# moving stage-2 toilet activates only at 280cm.  The exact bitmaps were
# measured from live fitted-canvas captures and intentionally keep the cell's
# whitespace so the same hamming window as digits 1/2 can be used.
DIGIT5_ROWS = (
    0x3ffc, 0x3ff0, 0x3ff0, 0x3000, 0x3000, 0x3000, 0x3000, 0x3000,
    0x3ff0, 0x3ff0, 0x003c, 0x003c, 0x000c, 0x000c, 0x000f, 0x000f,
    0xc00c, 0xc00c, 0xc03c, 0xc03c, 0xfff0, 0xfff0, 0x0000,
)
DIGIT4_ROWS = (
    0x0030, 0x00f0, 0x00f0, 0x00f0, 0x00f0, 0x0330, 0x0c30, 0x0c30,
    0x0c30, 0x0c30, 0x3030, 0x3030, 0xc030, 0xc030, 0xffff, 0xffff,
    0xffff, 0xffff, 0x0030, 0x0030, 0x0030, 0x0030, 0x0000,
)
DIGIT3_ROWS = (
    0x3ff0, 0xc03c, 0xc03c, 0x003c, 0x003c, 0x003c, 0x003c, 0x003c,
    0x03f0, 0x03f0, 0x00f0, 0x00f0, 0x000c, 0x000c, 0x000f, 0x000f,
    0xc00c, 0xc00c, 0xc03c, 0xc03c, 0xfff0, 0xfff0, 0x0000,
)

# Black exact core bitmap of digit "6".  A leading black 6 means a fresh
# sub-7000cm attempt (the exact 7000 initial value lasts only one decrement)
# and is used only to clear a stale finish latch after death.
DIGIT6_ROWS = (
    0x00f0, 0x00f0, 0x0c0c, 0x0c0c, 0x3000, 0x3000, 0x3000, 0xf000,
    0xf000, 0xf0f0, 0xf0f0, 0xf00c, 0xf00c, 0xc00c, 0xc00c, 0xf00c,
    0xf00c, 0x300c, 0x300c, 0x300c, 0x300c, 0x0c30, 0x0c30,
)

# Correctly rendered CJK HUD digits measured from live production-font
# captures.  Red anti-aliased text over the white HUD has the same core shape
# as the black distance digits before the 500cm warning color, so 5/1 were
# measured from black digit cells at the equivalent red threshold.
# These bitmaps are deliberately separate from the legacy missing-glyph-font
# bitmaps above: mixing the two families makes digit 3/5 separation marginal.
CJK_DIGIT5_ROWS = (
    0x7ff8, 0x7ff8, 0x7fe0, 0x7fe0, 0x6000, 0x6000, 0x6000, 0x6000,
    0x6000, 0x7fe0, 0x7fe0, 0x0078, 0x0078, 0x001e, 0x001e, 0x001e,
    0x001e, 0x001e, 0x001e, 0x0018, 0x0018, 0x7fe0, 0x7fe0,
)
CJK_DIGIT4_ROWS = (
    0x0060, 0x0078, 0x0078, 0x01f8, 0x01f8, 0x0678, 0x0678, 0x0678,
    0x1878, 0x1878, 0x6078, 0x6078, 0x8078, 0x8078, 0xfffe, 0xfffe,
    0xfffe, 0xfffe, 0x0078, 0x0078, 0x0078, 0x0078, 0x0000,
)
CJK_DIGIT3_ROWS = (
    0x7fe0, 0x6078, 0x6078, 0x0018, 0x0018, 0x0018, 0x0078, 0x0078,
    0x07e0, 0x07e0, 0x01f8, 0x01f8, 0x0018, 0x0018, 0x001e, 0x001e,
    0x001e, 0x001e, 0x8018, 0x8018, 0x7fe0, 0x7fe0, 0x0000,
)
CJK_DIGIT2_ROWS = (
    0x7fe0, 0x7fe0, 0x6078, 0x6078, 0x0078, 0x0078, 0x0018, 0x0078,
    0x0078, 0x0078, 0x0078, 0x0060, 0x0060, 0x0180, 0x0180, 0x0600,
    0x0600, 0x1800, 0x1800, 0x6000, 0x6000, 0xfffe, 0xfffe,
)
CJK_DIGIT1_ROWS = (
    0x0180, 0x0180, 0x0f80, 0x0f80, 0x0380, 0x0380, 0x0380, 0x0380,
    0x0380, 0x0380, 0x0380, 0x0380, 0x0380, 0x0380, 0x0380, 0x0380,
    0x0380, 0x0380, 0x0380, 0x0380, 0x0380, 0x3ff8, 0x3ff8,
)
# Restart digit 6 uses the strict black matcher, unlike the red digit rows
# above.  This is the strict-core bitmap from the same production-font HUD.
CJK_DIGIT6_ROWS = (
    0x01e0, 0x01e0, 0x0c00, 0x0c00, 0x3000, 0x3000, 0x3000, 0x3000,
    0x3000, 0x31e0, 0x31e0, 0x3018, 0x3018, 0x301e, 0x301e, 0x3006,
    0x3006, 0x301e, 0x301e, 0x3c18, 0x3c18, 0x0060, 0x0060,
)

RIGHT = "Right"
LEFT = "Left"
UP = "Up"
DOWN = "Down"
SPACE = "space"
SHIFT = "Shift_L"
ENTER = "Return"
# HSP treats arrow keys and WASD as independent bits in the same directional
# controls.  Pressing both forms together is ordinary keyboard input, but the
# game's two separate `my += 2` / `mx += 2` branches both fire.  That halves
# the vulnerable initial descent and the protected boss crossing without any
# renderer or page-state manipulation.  Vertical overshoot is clamped by the
# game, so the faster chord is safe for lane control.
RIGHT_KEYS = (RIGHT, "d")
LEFT_KEYS = (LEFT, "a")
UP_KEYS = (UP, "w")
DOWN_KEYS = (DOWN, "s")

def default_state_file() -> Path:
    return Path(__file__).resolve().parents[2] / "run" / "brain" / "toire-go" / "state.json"

def state_file() -> Path:
    override = os.environ.get("DOCICH_TOIRE_STATE_FILE")
    return Path(override) if override else default_state_file()

def load_state(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}

def save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, sort_keys=True, separators=(",", ":"))
        os.replace(tmp_name, path)
    except OSError:
        # Gameplay must never stop because the small state cache could not be
        # written.  The next cycle simply rebuilds the same bounded state.
        try:
            os.unlink(tmp_name)
        except (OSError, UnboundLocalError):
            pass

def _count_near_rgb(data: bytes, width: int, height: int, box, target, tolerance: int) -> int:
    left = max(0, min(width, int(box[0])))
    top = max(0, min(height, int(box[1])))
    right = max(left, min(width, int(box[2])))
    bottom = max(top, min(height, int(box[3])))
    if right <= left or bottom <= top:
        return 0
    if tolerance == 0:
        needle = bytes((target[0], target[1], target[2]))
        total = 0
        row_len = (right - left) * 3
        for y in range(top, bottom):
            start = (y * width + left) * 3
            end = start + row_len
            pos = start
            while True:
                pos = data.find(needle, pos, end)
                if pos < 0:
                    break
                if (pos - start) % 3 == 0:
                    total += 1
                pos += 1
        return total
    total = 0
    for y in range(top, bottom):
        row = y * width * 3
        for x in range(left, right):
            index = row + x * 3
            if (abs(data[index] - target[0]) <= tolerance
                    and abs(data[index + 1] - target[1]) <= tolerance
                    and abs(data[index + 2] - target[2]) <= tolerance):
                total += 1
    return total


def _exact_color_count_and_bounds(data: bytes, width: int, height: int, box, target) -> tuple[int, tuple[int, int, int, int] | None]:
    """Count an exact sprite color and return its pixel bounds in the box."""
    left = max(0, min(width, int(box[0])))
    top = max(0, min(height, int(box[1])))
    right = max(left, min(width, int(box[2])))
    bottom = max(top, min(height, int(box[3])))
    if right <= left or bottom <= top:
        return 0, None
    needle = bytes((target[0], target[1], target[2]))
    count = 0
    min_x = None
    min_y = None
    max_x = None
    max_y = None
    row_len = (right - left) * 3
    for y in range(top, bottom):
        start = (y * width + left) * 3
        end = start + row_len
        pos = start
        while True:
            pos = data.find(needle, pos, end)
            if pos < 0:
                break
            if (pos - start) % 3 == 0:
                count += 1
                x = left + (pos - start) // 3
                if min_x is None or x < min_x:
                    min_x = x
                if max_x is None or x > max_x:
                    max_x = x
                if min_y is None or y < min_y:
                    min_y = y
                if max_y is None or y > max_y:
                    max_y = y
            pos += 1
    if min_x is None:
        return 0, None
    return count, (min_x, min_y, max_x, max_y)


def _exact_color_count_and_min_x(data: bytes, width: int, height: int, box, target) -> tuple[int, int | None]:
    """Count an exact sprite color and return its leftmost x in the box."""
    count, bounds = _exact_color_count_and_bounds(data, width, height, box, target)
    return count, (bounds[0] if bounds is not None else None)


def _exact_color_components(
    data: bytes,
    width: int,
    height: int,
    box,
    target,
    *,
    max_points: int,
    connectivity: int = 8,
) -> list[tuple[int, int, int, int, int]]:
    """Return components as ``(count, min_x, min_y, max_x, max_y)`` tuples.

    The browser scales source sprites by two.  Even when parts of one source
    sprite are diagonally or one-pixel separated in the PNG, their exact-color
    scaled blocks therefore become one 8-connected component in the capture.
    Component labels are a much better sprite contract than one whole-mask
    bounding box: two enemies of the same type no longer collapse into a
    phantom position whose x comes from one sprite and whose y comes from
    another.  ``max_points`` keeps transition screens and corrupt captures
    bounded; legitimate simultaneous enemy masks are far below it.
    """
    left = max(0, min(width, int(box[0])))
    top = max(0, min(height, int(box[1])))
    right = max(left, min(width, int(box[2])))
    bottom = max(top, min(height, int(box[3])))
    if right <= left or bottom <= top:
        return []
    needle = bytes((target[0], target[1], target[2]))
    row_positions = {}
    total_points = 0
    row_len = (right - left) * 3
    for y in range(top, bottom):
        start = (y * width + left) * 3
        end = start + row_len
        pos = start
        while True:
            pos = data.find(needle, pos, end)
            if pos < 0:
                break
            if (pos - start) % 3 == 0:
                row_positions.setdefault(y, []).append(left + (pos - start) // 3)
                total_points += 1
                if total_points > max_points:
                    # Once the cap is crossed the final result is already
                    # fixed to []; dark transition screens otherwise scan the
                    # whole capture and build large row maps on every 250ms
                    # probe before reaching the same empty answer.
                    return []
            pos += 1

    # Run-length component labeling is the standard scanline form of
    # 8-connected components.  It avoids a per-pixel neighbor flood fill,
    # which matters because this brain samples every 250ms.  Horizontal runs
    # are compressed first; runs on adjacent rows then belong to the same
    # component when their x intervals overlap; 8-connectivity also accepts
    # diagonal contact.  The dark source sprite fills are split by diagonal
    # one-pixel corners, so strict 4-connectivity would leave the head,
    # torso, and legs as separate partial components and corrupt the derived
    # sprite origin.  The red probe keeps 4-connectivity to preserve its
    # separately validated fragment sizes.
    runs = []
    row_run_indexes = []
    for y in sorted(row_positions):
        indexes = []
        run_start = None
        previous_x = None
        for x in sorted(row_positions[y]):
            if run_start is None:
                run_start = previous_x = x
                continue
            if x == previous_x + 1:
                previous_x = x
                continue
            indexes.append(len(runs))
            runs.append((y, run_start, previous_x))
            run_start = previous_x = x
        if run_start is not None:
            indexes.append(len(runs))
            runs.append((y, run_start, previous_x))
        row_run_indexes.append((y, indexes))

    parent = list(range(len(runs)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left_index, right_index):
        left_root = find(left_index)
        right_root = find(right_index)
        if left_root != right_root:
            parent[right_root] = left_root

    previous_y = None
    previous_indexes = []
    diagonal = 1 if connectivity == 8 else 0
    for y, indexes in row_run_indexes:
        if previous_y == y - 1:
            previous_pos = 0
            for index in indexes:
                _run_y, start_x, end_x = runs[index]
                while (previous_pos < len(previous_indexes)
                       and runs[previous_indexes[previous_pos]][2] + diagonal < start_x):
                    previous_pos += 1
                scan_pos = previous_pos
                while scan_pos < len(previous_indexes):
                    previous_index = previous_indexes[scan_pos]
                    _prev_y, prev_start_x, prev_end_x = runs[previous_index]
                    if prev_start_x > end_x + diagonal:
                        break
                    union(index, previous_index)
                    scan_pos += 1
        previous_y = y
        previous_indexes = indexes

    grouped = {}
    for index, (y, start_x, end_x) in enumerate(runs):
        root = find(index)
        if root not in grouped:
            grouped[root] = [0, start_x, y, end_x, y]
        aggregate = grouped[root]
        aggregate[0] += end_x - start_x + 1
        aggregate[1] = min(aggregate[1], start_x)
        aggregate[2] = min(aggregate[2], y)
        aggregate[3] = max(aggregate[3], end_x)
        aggregate[4] = max(aggregate[4], y)
    return [tuple(aggregate) for aggregate in grouped.values()]


def _red_sprite_components(data: bytes, width: int, height: int, box) -> list[tuple[int, int]]:
    """Return connected exact-red sprite components as (pixel count, min x).

    The stage-2 enemy sprites contain exact RGB(255,0,0): the walker has two
    small red foot regions and the red-suited car driver has large red body
    regions.  Unlike the dark clothing colors, this red is absent from the
    cyan/window background, so it remains visible in high lanes where the
    older dark-color scan cannot separate sprites from static window frames.
    Red HUD digits are outside the caller's gameplay box.  The runner's small
    red chest emblem fragments are below the walker component threshold used
    by the caller, so no player-specific mask is needed here.
    """
    return [
        (count, min_x)
        for count, min_x, _min_y, _max_x, _max_y in _exact_color_components(
            data, width, height, box, (255, 0, 0), max_points=STAGE2_RED_ENEMY_MASK_MAX,
            connectivity=4,
        )
    ]


def _red_digit_hamming(data: bytes, width: int, height: int, left: int, top: int, rows: tuple[int, ...]) -> int:
    """Compare the first bottom-HUD digit cell with a fixed red digit bitmap."""
    if left < 0 or top < 0 or left + 16 > width or top + len(rows) > height:
        return 999
    diff = 0
    for yy, expected_row in enumerate(rows):
        row = (top + yy) * width * 3
        for xx in range(16):
            index = row + (left + xx) * 3
            red = (data[index] > 150 and data[index + 1] < 120 and data[index + 2] < 120
                   and data[index] > data[index + 1] * 1.5 and data[index] > data[index + 2] * 1.5)
            expected = bool(expected_row & (1 << (15 - xx)))
            if red != expected:
                diff += 1
    return diff


def _black_digit_hamming(data: bytes, width: int, height: int, left: int, top: int, rows: tuple[int, ...]) -> int:
    """Compare the first bottom-HUD digit cell with a fixed black digit bitmap."""
    if left < 0 or top < 0 or left + 16 > width or top + len(rows) > height:
        return 999
    diff = 0
    for yy, expected_row in enumerate(rows):
        row = (top + yy) * width * 3
        for xx in range(16):
            index = row + (left + xx) * 3
            black = data[index] < 60 and data[index + 1] < 60 and data[index + 2] < 60
            expected = bool(expected_row & (1 << (15 - xx)))
            if black != expected:
                diff += 1
    return diff


def _select_approach_digit(approach_diffs) -> tuple[int | None, int]:
    """Return the winning countdown digit only when the bitmap vote is clear."""
    ranked = sorted(approach_diffs, key=lambda item: item[1])
    digit, best = ranked[0]
    runner_up = ranked[1][1]
    if best > DISTANCE_FINISH_HAMMING_MAX or runner_up - best < STAGE2_APPROACH_DIGIT_MIN_MARGIN:
        return None, best
    return digit, best


def _digit_hamming_at_hud_positions(
    data: bytes,
    width: int,
    height: int,
    canvas_left: int,
    canvas_top: int,
    digit_x_shift: int,
    digit_y_shift: int,
    legacy_rows: tuple[int, ...],
    cjk_rows: tuple[int, ...],
    matcher,
) -> int:
    """Probe both the legacy missing-glyph and production CJK HUD digit cells."""
    base_left = canvas_left + 78 + digit_x_shift
    best = 999
    for x_shift, rows in ((0, legacy_rows), (CJK_DIGIT_X_SHIFT, cjk_rows)):
        for dx in (-1, 0, 1):
            # CJK digits have a one-pixel font-ascent difference even without
            # canvas scaling; keep the same bounded vertical tolerance in both
            # layouts rather than encoding per-digit vertical origins.
            for dy in (-1, 0, 1):
                best = min(best, matcher(
                    data, width, height,
                    base_left + x_shift + dx, canvas_top + 384 + digit_y_shift + dy, rows,
                ))
    return best


def _player_position(
    data: bytes, width: int, height: int,
    left: int, top: int, right: int, bottom: int,
) -> tuple[float, float] | None:
    """Locate the runner from its unique exact skin color in the scaled canvas.

    The sprite is scaled by two.  In the first animation cell the leftmost
    skin pixel is 10 internal pixels right of the sprite origin and its top is
    6 internal pixels below it.  Those offsets are stable across the two run
    frames in live captures, so integer internal coordinates are enough for
    lane control and avoid any OCR/model dependency.
    """
    clipped_left = max(0, left)
    clipped_top = max(0, top)
    clipped_right = min(width, right)
    clipped_bottom = min(height, bottom)
    if clipped_right <= clipped_left or clipped_bottom <= clipped_top:
        return None
    needle = bytes((255, 162, 117))
    count = 0
    min_x = None
    min_y = None
    row_len = (clipped_right - clipped_left) * 3
    for y in range(clipped_top, clipped_bottom):
        start = (y * width + clipped_left) * 3
        end = start + row_len
        pos = start
        while True:
            pos = data.find(needle, pos, end)
            if pos < 0:
                break
            if (pos - start) % 3 == 0:
                count += 1
                x = clipped_left + (pos - start) // 3
                if min_x is None or x < min_x:
                    min_x = x
                if min_y is None:
                    min_y = y
            pos += 1
    if count < 20 or min_x is None or min_y is None:
        return None
    return ((min_x - left - 20) / 2.0, (min_y - top) / 2.0 - 6.0)

def _read_ffmpeg_rgb_image(
    path: str, crop_scale: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, bytes]:
    """Decode a local screenshot through the ffmpeg binary the adapter already requires.

    Pillow is the fast path where the optional screen tooling is installed, but
    the game agent must not silently lose stage detection on a minimal
    production Python install.  ffmpeg writes a simple binary PPM stream; only
    that fixed shape is accepted and malformed output fails closed to neutral
    probes rather than guessed gameplay input.
    """
    command = [
        "ffmpeg", "-loglevel", "error", "-i", path,
    ]
    if crop_scale is not None:
        crop_x, crop_y, crop_width, crop_height = crop_scale
        command += [
            "-vf",
            f"crop={crop_width}:{crop_height}:{crop_x}:{crop_y},"
            f"scale={GAME_CANVAS_WIDTH}:{GAME_CANVAS_HEIGHT}:flags=neighbor",
        ]
    command += [
        "-frames:v", "1", "-f", "image2pipe", "-c:v", "ppm", "-",
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError("ffmpeg could not decode screenshot")
    match = re.match(rb"^P6\s+(\d+)\s+(\d+)\s+255\s", result.stdout)
    if match is None:
        raise ValueError("unexpected ffmpeg ppm header")
    width = int(match.group(1))
    height = int(match.group(2))
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError("screenshot dimensions are outside the bounded shape")
    pixels = result.stdout[match.end():]
    if len(pixels) != width * height * 3:
        raise ValueError("unexpected ffmpeg ppm payload length")
    return width, height, pixels


def _read_rgb_image(
    path: str, crop_scale: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, bytes]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            rgb = image.convert("RGB")
            if crop_scale is not None:
                crop_x, crop_y, crop_width, crop_height = crop_scale
                rgb = rgb.crop((crop_x, crop_y, crop_x + crop_width, crop_y + crop_height))
                rgb = rgb.resize(
                    (GAME_CANVAS_WIDTH, GAME_CANVAS_HEIGHT),
                    Image.Resampling.NEAREST,
                )
            return rgb.width, rgb.height, rgb.tobytes()
    except ImportError:
        return _read_ffmpeg_rgb_image(path, crop_scale)


def _fitted_canvas_crop(meta: dict | None) -> tuple[int, int, int, int] | None:
    """Return the scaled CSS canvas crop when the capture hook fitted it.

    The presentation hook scales the 640x420 canvas with nearest-neighbor
    rendering.  Reconstructing that crop back to 640x420 keeps the small
    digit/skin probes exact-color based instead of forcing every probe to
    understand fractional browser scaling.
    """
    if not isinstance(meta, dict) or meta.get("browser_fit_game_canvas") is not True:
        return None
    window = meta.get("browser_window")
    if not isinstance(window, dict):
        return None
    x = window.get("x")
    y = window.get("y")
    window_width = window.get("width")
    window_height = window.get("height")
    if not (type(x) is int and type(y) is int
            and type(window_width) is int and type(window_height) is int
            and x >= 0 and y >= 0 and window_width > 0 and window_height > 0):
        return None
    scale = min(
        window_width / GAME_CANVAS_WIDTH,
        window_height / GAME_CANVAS_HEIGHT,
    )
    scaled_width = GAME_CANVAS_WIDTH * scale
    scaled_height = GAME_CANVAS_HEIGHT * scale
    precise_left = x + (window_width - scaled_width) / 2
    precise_top = y + (window_height - scaled_height) / 2
    left = int(round(precise_left))
    right = int(round(precise_left + scaled_width))
    top = int(round(precise_top))
    bottom = int(round(precise_top + scaled_height))
    return (left, top, max(1, right - left), max(1, bottom - top))

def _canvas_origin(width: int, height: int, meta: dict | None) -> tuple[int, int, int, int]:
    """Return the browser-window canvas area inside a full-display screenshot."""
    window = meta.get("browser_window") if isinstance(meta, dict) else None
    if isinstance(window, dict):
        x = window.get("x")
        y = window.get("y")
        window_width = window.get("width")
        window_height = window.get("height")
        if (type(x) is int and type(y) is int
                and type(window_width) is int and type(window_height) is int
                and 0 <= x < width and 0 <= y < height
                and 0 < window_width <= width - x and 0 < window_height <= height - y):
            return (
                x, y + HSP_SHELL_TOP_PX,
                window_width, max(0, window_height - HSP_SHELL_TOP_PX),
            )
    return 0, HSP_SHELL_TOP_PX, width, max(0, height - HSP_SHELL_TOP_PX)

def screenshot_features(path: str | None, meta: dict | None = None) -> dict:
    """Return bounded stage probes, or neutral values when unavailable."""
    if not path:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0,
            "stage2_toilet": 0, "stage2_toilet_x": None,
            "stage2_man_x": None, "stage2_man_y": None,
            "stage2_car_x": None, "stage2_car_y": None,
            "stage2_man_components": [], "stage2_car_components": [],
            "stage1_man_x": None, "stage1_car_x": None,
            "distance_finish_diff": 999, "distance_finish_digit2_diff": 999,
            "distance_approach_diff": 999,
            "distance_approach_digit": None, "stage2_red_enemy_x": None,
            "stage2_red_walker_x": None, "stage2_red_car_x": None,
            "restart_digit_diff": 999, "player_x": None, "player_y": None}
    try:
        crop_scale = _fitted_canvas_crop(meta)
        width, height, data = _read_rgb_image(path, crop_scale)
        # The game canvas is 640x420 and centered in the browser viewport.
        # The large gameplay fills are exact flat colors
        # in live Chrome captures, so exact byte scans stay cheap even at
        # this game's short observation interval.  A fitted browser canvas is
        # first reconstructed to the same logical 640x420 shape, so the scan
        # coordinates below intentionally remain shared by both layouts.
        if crop_scale is not None:
            canvas_left = 0
            canvas_right = min(width, GAME_CANVAS_WIDTH)
            canvas_top = 0
            canvas_bottom = min(height, GAME_CANVAS_HEIGHT)
        else:
            window_x, window_y, window_width, _window_height = _canvas_origin(width, height, meta)
            canvas_left = max(0, window_x + (window_width - 640) // 2)
            canvas_right = min(width, canvas_left + 640)
            canvas_top = max(0, window_y)
            canvas_bottom = min(height, canvas_top + GAME_CANVAS_HEIGHT)
        cyan = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, canvas_top + 20, canvas_right, min(canvas_bottom, canvas_top + 180)),
            (0, 255, 255),
            0,
        )
        red = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, min(canvas_bottom, canvas_top + 370), canvas_right, canvas_bottom),
            (255, 0, 0),
            0,
        )
        # Stage 1's toilet is mostly exact RGB(192,192,192); no other large
        # gameplay sprite uses that flat gray.  It sits lower on the screen.
        stage1_toilet = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, canvas_top + 145, canvas_right, min(canvas_bottom, canvas_top + 320)),
            (192, 192, 192),
            0,
        )
        stage2_toilet, stage2_toilet_min_x = _exact_color_count_and_min_x(
            data,
            width,
            height,
            (canvas_left, canvas_top + 35, canvas_right, min(canvas_bottom, canvas_top + 170)),
            (28, 28, 28),
        )
        stage2_toilet_x = None
        probe_x_shift = FITTED_PROBE_X_SHIFT if crop_scale is not None else 0
        if stage2_toilet >= STAGE2_TOILET_MIN and stage2_toilet_min_x is not None:
            # The dark fill reaches the sprite's left edge on its wide rows,
            # so the leftmost exact pixel maps directly back to internal x.
            stage2_toilet_x = (stage2_toilet_min_x - canvas_left) / 2.0 - probe_x_shift
        enemy_box = (
            canvas_left,
            canvas_top + 190,
            canvas_right,
            min(canvas_bottom, canvas_top + 350),
        )
        man_components = _exact_color_components(
            data, width, height, enemy_box, (20, 20, 20),
            max_points=STAGE2_TYPED_ENEMY_MASK_MAX,
        )
        car_components = _exact_color_components(
            data, width, height, enemy_box, (15, 15, 15),
            max_points=STAGE2_TYPED_ENEMY_MASK_MAX,
        )

        def typed_positions(components, minimum, min_fill_x, min_fill_y):
            positions = []
            for count, min_x, min_y, _max_x, _max_y in components:
                if count < minimum:
                    continue
                # Component labeling keeps same-type enemies separate, so the
                # component's left edge again belongs to one sprite rather than
                # a passed rear enemy.  That edge is more reliable than the
                # right edge here: waru's rightmost exact fill is in its lower
                # legs and can be clipped by the gameplay scan box.  The
                # upstream fill starts at min_fill_x, while its top is stable
                # at min_fill_y, so both edges map back to the sprite top-left
                # coordinate used by collision logic.
                sprite_x = (min_x - canvas_left) / 2.0 - probe_x_shift - min_fill_x
                sprite_y = (min_y - canvas_top) / 2.0 - min_fill_y
                positions.append((sprite_x, sprite_y))
            positions.sort(key=lambda position: position[0], reverse=True)
            return positions[:8]

        stage2_man_positions = typed_positions(man_components, STAGE2_MAN_MIN, 2.0, 2.0)
        stage2_car_positions = typed_positions(car_components, STAGE2_CAR_MIN, 3.0, 0.0)
        stage2_man_x = None
        stage2_man_y = None
        if stage2_man_positions:
            stage2_man_x, stage2_man_y = stage2_man_positions[0]
        stage2_car_x = None
        stage2_car_y = None
        if stage2_car_positions:
            stage2_car_x, stage2_car_y = stage2_car_positions[0]
        wide_enemy_box = (
            canvas_left,
            canvas_top + 35,
            canvas_right,
            min(canvas_bottom, canvas_top + 350),
        )
        stage1_man_count, stage1_man_bounds = _exact_color_count_and_bounds(
            data, width, height, wide_enemy_box, (255, 190, 125),
        )
        stage1_car_count, stage1_car_bounds = _exact_color_count_and_bounds(
            data, width, height, wide_enemy_box, (0, 64, 64),
        )
        stage1_man_x = None
        if stage1_man_count >= STAGE1_MAN_MIN and stage1_man_bounds is not None:
            # The finish gate needs the foremost residual enemy, while stage-1
            # sprites walk right-to-left.  A whole-color left edge therefore
            # belongs to a passed rear enemy whenever two instances are on
            # screen and can falsely prove the playfield clear.  Use the
            # rightmost exact-color evidence instead.  In the source sprites
            # the skin fill reaches internal x=38 (man1; man2 ends at x=37),
            # so convert that edge back to the sprite origin.  Overlapping
            # enemies remain conservative because the foremost exact pixel is
            # still part of the leading cluster.
            stage1_man_x = (stage1_man_bounds[2] - canvas_left) / 2.0 - probe_x_shift - 38.0
        stage1_car_x = None
        if stage1_car_count >= STAGE1_CAR_MIN and stage1_car_bounds is not None:
            # car.png's dark-cyan fill reaches internal x=39.  As above, the
            # right edge is the foremost-enemy evidence required by the finish
            # gate; using the left edge lets a passed rear car hide an enemy
            # still ahead of the runner.
            stage1_car_x = (stage1_car_bounds[2] - canvas_left) / 2.0 - probe_x_shift - 39.0
        red_enemy_components = _red_sprite_components(
            data, width, height, wide_enemy_box,
        )
        red_enemy_candidates = []
        red_walker_candidates = []
        red_car_candidates = []
        significant_red_components = [
            (count, min_x) for count, min_x in red_enemy_components
            if count >= STAGE2_RED_ENEMY_COMPONENT_MIN
        ]
        for _count, min_x in significant_red_components:
            # Dark rows split the red-suited fast enemy into several connected
            # fragments.  Classify each fragment by the red total inside one
            # rendered sprite-width window rather than by its own connectivity
            # component; otherwise the small isolated foot/body fragments of a
            # fast enemy would be mislabeled as a walker in every other animation
            # frame.  Two distinct enemies close enough to share this window
            # already overlap the same x danger zone, so the conservative fast
            # classification is appropriate there as well.
            sprite_red_total = sum(
                other_count
                for other_count, other_min_x in significant_red_components
                if abs(other_min_x - min_x) <= STAGE2_RED_SPRITE_GROUP_RADIUS_PX
            )
            # Both walker's feet and the car driver's red body start a few
            # pixels inside their sprites.  The exact inset is less important
            # than a stable monotonic x; taking the rightmost candidate keeps
            # a far enemy visible even when red fragments of a nearer enemy
            # are also present.
            enemy_x = (min_x - canvas_left) / 2.0 - probe_x_shift - 4.0
            red_enemy_candidates.append(enemy_x)
            if sprite_red_total >= STAGE2_RED_CAR_TOTAL_MIN:
                red_car_candidates.append(enemy_x)
            else:
                red_walker_candidates.append(enemy_x)
        stage2_red_enemy_x = max(red_enemy_candidates, default=None)
        stage2_red_walker_x = max(red_walker_candidates, default=None)
        stage2_red_car_x = max(red_car_candidates, default=None)
        digit_x_shift = FITTED_DIGIT_X_SHIFT if crop_scale is not None else 0
        digit_y_shift = FITTED_DIGIT_Y_SHIFT if crop_scale is not None else 0
        digit1_diff = _digit_hamming_at_hud_positions(
            data, width, height, canvas_left, canvas_top, digit_x_shift, digit_y_shift,
            DIGIT1_ROWS, CJK_DIGIT1_ROWS, _red_digit_hamming,
        )
        digit2_diff = _digit_hamming_at_hud_positions(
            data, width, height, canvas_left, canvas_top, digit_x_shift, digit_y_shift,
            DIGIT2_ROWS, CJK_DIGIT2_ROWS, _red_digit_hamming,
        )
        distance_finish_diff = min(digit1_diff, digit2_diff)
        approach_diffs = []
        for digit, legacy_rows, cjk_rows in (
            (5, DIGIT5_ROWS, CJK_DIGIT5_ROWS),
            (4, DIGIT4_ROWS, CJK_DIGIT4_ROWS),
            (3, DIGIT3_ROWS, CJK_DIGIT3_ROWS),
        ):
            approach_diffs.append((digit, _digit_hamming_at_hud_positions(
                data, width, height, canvas_left, canvas_top, digit_x_shift, digit_y_shift,
                legacy_rows, cjk_rows, _red_digit_hamming,
            )))
        # Digits 1/2 are deliberately excluded here: starting the vertical
        # stream transition that late would spend a foreground cancel in the
        # short moving-toilet window for almost no pre-climb benefit.  They
        # remain represented by distance_finish_diff, which drives the older
        # exact finish latch below.  The winning 5/4/3 digit is still exposed:
        # 5/4 are early enough for bounded enemy-crossing movement, while 3 is
        # already the return-to-x10 window before moving-toilet activation.
        approach_digit, distance_approach_diff = _select_approach_digit(approach_diffs)
        restart_digit_diff = _digit_hamming_at_hud_positions(
            data, width, height, canvas_left, canvas_top, digit_x_shift, digit_y_shift,
            DIGIT6_ROWS, CJK_DIGIT6_ROWS, _black_digit_hamming,
        )
        player = _player_position(
            data, width, height, canvas_left, canvas_top, canvas_right, min(canvas_bottom, canvas_top + 370),
        )
        if crop_scale is not None and player is not None:
            player = (player[0] - FITTED_PROBE_X_SHIFT, player[1])
        return {
            "stage2_cyan": cyan,
            "red_hud": red,
            "stage1_toilet": stage1_toilet,
            "stage2_toilet": stage2_toilet,
            "stage2_toilet_x": stage2_toilet_x,
            "stage2_man_x": stage2_man_x,
            "stage2_man_y": stage2_man_y,
            "stage2_car_x": stage2_car_x,
            "stage2_car_y": stage2_car_y,
            "stage2_man_components": stage2_man_positions,
            "stage2_car_components": stage2_car_positions,
            "stage1_man_x": stage1_man_x,
            "stage1_car_x": stage1_car_x,
            "distance_finish_diff": distance_finish_diff,
            "distance_finish_digit2_diff": digit2_diff,
            "distance_approach_diff": distance_approach_diff,
            "distance_approach_digit": approach_digit,
            "stage2_red_enemy_x": stage2_red_enemy_x,
            "stage2_red_walker_x": stage2_red_walker_x,
            "stage2_red_car_x": stage2_red_car_x,
            "restart_digit_diff": restart_digit_diff,
            "player_x": player[0] if player is not None else None,
            "player_y": player[1] if player is not None else None,
        }
    except Exception:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0,
            "stage2_toilet": 0, "stage2_toilet_x": None,
            "stage2_man_x": None, "stage2_man_y": None,
            "stage2_car_x": None, "stage2_car_y": None,
            "stage2_man_components": [], "stage2_car_components": [],
            "stage1_man_x": None, "stage1_car_x": None,
            "distance_finish_diff": 999, "distance_finish_digit2_diff": 999,
            "distance_approach_diff": 999,
            "distance_approach_digit": None, "stage2_red_enemy_x": None,
            "stage2_red_walker_x": None, "stage2_red_car_x": None,
            "restart_digit_diff": 999, "player_x": None, "player_y": None}

def clear_attempt_state(state: dict) -> None:
    """Clear per-attempt movement state once the current attempt is over."""
    for key in STAGE1_ATTEMPT_STATE_KEYS + STAGE2_ATTEMPT_STATE_KEYS + ("stage2_latched",):
        state.pop(key, None)


def begin_lane_init(state: dict, now: float) -> None:
    """Start the controlled initial descent and clear any fixed-UI state."""
    state["lane_init_active"] = True
    state["lane_init_since"] = now
    state["lane_init_cancel_sent"] = False
    state.pop("lane_init_last_cancel", None)
    state["lane_init_ready_ticks"] = 0
    state["prestart"] = False
    state.pop("prestart_since", None)
    state.pop("prestart_cancel_sent", None)
    state.pop("prestart_last_cancel", None)
    state.pop("prestart_released", None)
    state.pop("opening_candidate", None)
    state.pop("opening_candidate_until", None)
    state.pop("restart_armed", None)
    state.pop("restart_armed_since", None)
    # Restart evidence must clear finish state even when the leading distance
    # digit never left 6xxx on the failed attempt.  Otherwise a death during
    # the toilet approach would make the next 7000cm run resume the grounded
    # finish script instead of the normal jump chain.
    clear_attempt_state(state)


def enter_action(state: dict, now: float) -> dict | None:
    last_enter = state.get("last_enter")
    if type(last_enter) not in (int, float) or now - float(last_enter) >= ENTER_PERIOD_S:
        state["last_enter"] = now
        # Enter is start/restart UI input, not movement.  Keep it as an
        # independent bounded stream so it does not cancel the continuous
        # Space/Shift streams and reopen a landing-frame collision window.
        return {
            "type": "tap_seq",
            "keys": [ENTER],
            "hold_ms": 40,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        }
    return None

def _typed_stage2_enemy_positions(probes: dict, prefix: str) -> list[tuple[float, float]]:
    """Return per-sprite positions for one typed stage-2 enemy probe.

    ``screenshot_features`` exposes a bounded component list because two
    same-type enemies can be active in different lanes at once.  Keep the
    legacy scalar pair as a fallback for older tests and hand-built probes;
    it is not enough for production sprites, but dropping it would silently
    weaken existing callers.
    """
    positions = []
    components = probes.get(f"{prefix}_components")
    if isinstance(components, list):
        for component in components:
            if not (isinstance(component, (list, tuple)) and len(component) >= 2):
                continue
            enemy_x, enemy_y = component[0], component[1]
            if type(enemy_x) in (int, float) and type(enemy_y) in (int, float):
                positions.append((float(enemy_x), float(enemy_y)))
    if positions:
        return positions
    enemy_x = probes.get(f"{prefix}_x")
    enemy_y = probes.get(f"{prefix}_y")
    if type(enemy_x) in (int, float) and type(enemy_y) in (int, float):
        return [(float(enemy_x), float(enemy_y))]
    return []


def stage2_avoidance_target(
    probes: dict,
    player_x: float | None,
    *,
    preclimb_window: bool = False,
) -> float | None:
    """Return a temporary right-side target for dangerous stage-2 enemies.

    Waiting at x=10 makes every dangerous enemy eventually overlap the runner;
    survival then depends on whether that overlap happens to be airborne.
    Crossing the enemy instead uses the same collision skip positively: the
    runner passes through the x danger zone while jump!=0, and once the enemy
    is behind, its own leftward motion increases separation.  Enemy sprites
    are probe-only evidence here.  During the long bottom-lane run, high-lane
    enemies and enemies still far to the right do not alter the normal x=10
    target.  The short pre-climb is different: the runner is intentionally
    leaving that bottom lane, so the fixed bottom-lane filter is stale exactly
    when typed walkers/cars at higher lanes become relevant.  The pre-climb
    caller therefore passes ``preclimb_window`` and opts into the lane-independent
    typed-enemy path as well as the typeless red sprite probe.  This remains
    bounded by the same type-specific x distances and by the caller's x=125
    pre-climb cap; it is not a finish-phase horizontal avoidance revival.
    """
    if type(player_x) not in (int, float):
        return None
    px = float(player_x)
    candidates = []
    for prefix, cross_distance in (
        ("stage2_man", STAGE2_MAN_CROSS_DISTANCE),
        ("stage2_car", STAGE2_CAR_CROSS_DISTANCE),
    ):
        for ex, ey in _typed_stage2_enemy_positions(probes, prefix):
            if ey < STAGE2_ENEMY_DANGER_Y and not preclimb_window:
                continue
            # Ignore a sprite that has already left the collision scene.  Until
            # then the target remains enemy+45 even after the runner is ahead:
            # immediately walking back left toward a slow walker could otherwise
            # re-enter the same radius-25 danger zone.
            if ex < -20.0 or ex > px + cross_distance:
                continue
            candidates.append(ex + STAGE2_ENEMY_CLEAR_MARGIN)
    if preclimb_window:
        for x_key, cross_distance in (
            ("stage2_red_walker_x", STAGE2_PRECLIMB_RED_WALKER_CROSS_DISTANCE),
            ("stage2_red_car_x", STAGE2_PRECLIMB_RED_CAR_CROSS_DISTANCE),
        ):
            enemy_x = probes.get(x_key)
            if type(enemy_x) in (int, float):
                ex = float(enemy_x)
                if -20.0 <= ex <= px + cross_distance:
                    candidates.append(ex + STAGE2_ENEMY_CLEAR_MARGIN)
    if not candidates:
        return None
    # The game clamps rightward movement at x=280.  If several dangerous
    # enemies are close, the rightmost clear point also clears the others.
    return min(280.0, max(candidates))


def stage2_finish_enemy_blocked(probes: dict, player_x: float | None) -> bool:
    """Return whether any stage-2 enemy is still ahead of the finish climb.

    Enemy respawning stops when the moving toilet activates, so the dangerous
    population is finite.  While jump!=0 collision checks are skipped entirely;
    keeping the jump chain therefore dominates canceling it into a lane that an
    enemy has not passed yet.  An enemy already more than the collision radius
    behind the runner cannot catch up again because the enemy keeps moving
    left while the finish climb gives the runner no rightward input.
    """
    px = float(player_x) if type(player_x) in (int, float) else STAGE2_NORMAL_X
    for prefix in ("stage2_man", "stage2_car"):
        for enemy_x, _enemy_y in _typed_stage2_enemy_positions(probes, prefix):
            if enemy_x > px - 30.0:
                return True
    enemy_x = probes.get("stage2_red_enemy_x")
    return type(enemy_x) in (int, float) and float(enemy_x) > px - 30.0


def continuous_run_actions(
    player_x: float | None,
    target_x: float = STAGE1_NORMAL_X,
    vertical_keys: tuple[str, ...] = DOWN_KEYS,
    *,
    shift_enabled: bool = True,
) -> list[dict]:
    """Keep the runner airborne with a dense bounded input grid.

    Live browser measurement is decisive for the input shape here: one long
    Space hold jumps once but does not reliably re-arm after landing in this
    Emscripten/HSP build.  A 20ms-down/10ms-up pulse grid is the empirical
    compromise on this software-rendered path: very short pulses can end
    between browser input samples, while much sparser pulses leave more
    frames in which the landing happens before any fresh keydown.  The exact
    browser input coalescing mechanism is not part of the contract; the
    bounded grid simply keeps ordered release and press transitions close to
    the frame interval.  The stream is finite so a crashed agent cannot hold
    the keyboard forever, but long enough that adapter-side replacement seams
    are rare.
    Shift is normally included because the long 7000cm run must finish before
    ``morePower`` is consumed.  The short stage-2 pre-climb can deliberately
    disable it: that spends a bounded amount of extra power, but distance,
    residual enemies and the moving toilet all advance at base speed while
    the runner's horizontal/vertical input speed is unchanged.  The slower
    final approach therefore gives the quarter-second brain loop more real
    decision opportunities without changing any game-state variable.
    The vertical direction is held in its own stream: vertical input is
    ignored while airborne, but each imperfect landing frame moves the lane.
    Down is intentionally used during the long run because random obstacle y
    positions are least dense around the bottom collision point.  Stage 2's
    finish approach deliberately switches the same stream to Up after a
    one-shot foreground cancel, using those same unavoidable landing frames to
    pre-climb before the moving toilet arrives.  Right/Left are separate small
    streams because horizontal position does not affect forward progress.
    Stage-specific targets choose the migration direction; the movement itself
    is safe precisely because it happens during the collision-skipping jump
    chain.
    """
    actions = [
        {
            "type": "tap_seq",
            "keys": [SPACE],
            "hold_ms": SPACE_PULSE_HOLD_MS,
            "gap_ms": SPACE_PULSE_GAP_MS,
            "count": SPACE_PULSES,
            "background": True,
        },
        {
            "type": "tap_seq",
            "keys": list(vertical_keys),
            "hold_ms": VERTICAL_HOLD_MS,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        },
    ]
    if shift_enabled:
        actions.insert(1, {
            "type": "tap_seq",
            "keys": [SHIFT],
            "hold_ms": SHIFT_HOLD_MS,
            "gap_ms": SHIFT_GAP_MS,
            "count": SHIFT_PULSES,
            "background": True,
        })
    if type(player_x) in (int, float):
        if player_x < target_x - 6:
            horizontal = RIGHT_KEYS
        elif player_x > target_x + 6:
            horizontal = LEFT_KEYS
        else:
            horizontal = None
        if horizontal is not None:
            actions.append({
                "type": "tap_seq",
                "keys": list(horizontal),
                "hold_ms": HORIZONTAL_HOLD_MS,
                "gap_ms": 0,
                "count": 1,
                "background": True,
            })
    return actions

def finish_approach_actions(player_x: float | None, player_y: float | None) -> list[dict]:
    """Return jump-lock actions with boss-safe horizontal movement.

    Collision checks are skipped for the whole jump arc in the HSP game loop,
    while horizontal movement itself remains available airborne.  The correct
    crossing pattern is therefore not the earlier high-arc-only gate: advance
    whenever the runner is measurably above the bottom lane, but never when
    grounded inside the boss's x reach.  Far left movement is still allowed
    when grounded because the boss collision radius cannot yet reach the
    runner there.
    """
    actions = continuous_run_actions(None, target_x=STAGE1_TOILET_X)
    if type(player_x) not in (int, float):
        return actions
    # In the normal finish contract the grounded lane is y=150.  The exact
    # skin probe has small frame-dependent noise, so y<145 is the conservative
    # airborne test.  Unlike a vertical-separation gate this uses nearly the
    # whole protected jump arc; the game skips collision while jump!=0.
    airborne = (
        type(player_y) in (int, float)
        and float(player_y) < FINISH_APPROACH_AIRBORNE_Y
    )
    grounded_but_safe = float(player_x) < FINISH_APPROACH_GROUND_SAFE_X
    boss_clear = float(player_x) >= STAGE1_FINISH_BOSS_SAFE_X
    if not (airborne or grounded_but_safe or boss_clear):
        return actions
    horizontal = None
    if player_x < FINISH_TOILET_X_MIN:
        horizontal = RIGHT_KEYS
    elif player_x > FINISH_TOILET_X_MAX:
        horizontal = LEFT_KEYS
    if horizontal is not None:
        actions.append({
            "type": "tap_seq",
            "keys": list(horizontal),
            "hold_ms": FINISH_APPROACH_HORIZONTAL_HOLD_MS,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        })
    return actions

def stage1_finish_enemy_blocked(probes: dict, player_x: float | None) -> bool:
    """Return whether stage-1 enemy evidence is still ahead of the fixed toilet.

    The fixed stage-1 toilet itself contains enough exact RGB(15,15,15) to
    satisfy the stage-2 dark-car probe at a constant x~250,y~95.  Using that
    probe for the finish therefore makes the playfield look permanently
    occupied even after every real enemy has left.  Stage-1 enemies instead
    use distinct exact skin/dark-cyan fills that neither the runner nor the
    fixed toilet contains.  Precise lane/type separation is unnecessary here:
    enemy respawning has already stopped in boss mode, so any residual enemy
    still ahead in x can intersect the vertical climb.
    """
    px = float(player_x) if type(player_x) in (int, float) else STAGE2_NORMAL_X
    for key in ("stage1_man_x", "stage1_car_x"):
        enemy_x = probes.get(key)
        if type(enemy_x) in (int, float) and float(enemy_x) > px - 30.0:
            return True
    return False


def cancel_streams_action() -> dict:
    # Enter is inert during active gameplay but is a normal foreground action,
    # so BrowserAdapter uses it to cancel every background movement stream.
    # Dedicated finish inputs after this action can then be airborne-free.
    return {"type": "key", "keys": [ENTER], "hold_ms": 40}

def decide(obs: dict, *, state_path: Path | None = None) -> tuple[list[dict], dict]:
    now = obs.get("ts")
    if type(now) not in (int, float):
        now = time.time()
    now = float(now)
    path = state_path if state_path is not None else state_file()
    state = load_state(path)
    if state.get("schema") not in (None, STATE_SCHEMA):
        state = {}

    # A corner restart tears down the browser and agent but not necessarily
    # this small cache.  Any observation gap far longer than the 500ms loop is
    # therefore treated as a new run; otherwise a stale finish latch could
    # leave the next attempt grounded forever.
    last_seen = state.get("last_seen")
    if type(last_seen) in (int, float) and now - float(last_seen) > STALE_AFTER_S:
        state = {}
    state["schema"] = STATE_SCHEMA
    state["last_seen"] = now

    probes = screenshot_features(obs.get("screenshot"), obs.get("meta"))
    stage2_probe = probes["stage2_cyan"] >= STAGE2_CYAN_MIN
    if stage2_probe:
        # Death/clear transitions can lose the cyan probe for a few frames
        # before the fixed UI pose is recognized.  Without this latch those
        # frames look like stage 1 and would start a right-side migration
        # stream that the next lane-init then has to cancel.  Every genuine
        # new attempt starts stage 1 through begin_lane_init(), which clears
        # the latch there.
        state["stage2_latched"] = True
    stage2 = stage2_probe or state.get("stage2_latched") is True
    red_hud = probes["red_hud"] >= RED_HUD_MIN
    player_x = probes.get("player_x")
    player_y = probes.get("player_y")

    opening_pose = (
        type(player_x) in (int, float)
        and type(player_y) in (int, float)
        and OPENING_PLAYER_X_MIN <= float(player_x) <= OPENING_PLAYER_X_MAX
        and OPENING_PLAYER_Y_MIN <= float(player_y) <= OPENING_PLAYER_Y_MAX
    )
    if opening_pose:
        opening_ticks = int(state.get("opening_pose_ticks") or 0) + 1
        if state.get("restart_armed") is True:
            # Treat the arm as twelve seconds after the last fixed-UI sighting,
            # not after the first one.  Slow browser startup or unanswered Enter
            # can otherwise consume the whole arm while the game is still on the
            # fixed screen, including the twenty-second prestart fallback, and
            # the first live x=10,y=60 frame would no longer start lane-init.
            # Once gameplay begins the fixed pose disappears immediately, so
            # the post-UI window stays short instead of widening the ordinary
            # jump-pose false-positive window.
            state["restart_armed_since"] = now
    else:
        opening_ticks = 0
        candidate_until = state.get("opening_candidate_until")
        if type(candidate_until) not in (int, float) or now >= float(candidate_until):
            state.pop("opening_candidate", None)
            state.pop("opening_candidate_until", None)
        state.pop("prestart_released", None)
    state["opening_pose_ticks"] = opening_ticks
    if opening_ticks == 1:
        # Do not emit a fresh jump stream on the first fixed-pose reading.
        # Requiring two readings without such a candidate state otherwise
        # guarantees one leaky Space stream at every game-over/title screen.
        # Existing streams are not cancelled yet: a real jump can pass through
        # this quantized pose for one frame, and the long-lived streams already
        # continue without needing replacement.  If the pose persists, the next
        # reading becomes full prestart and performs the cancel.
        state["opening_candidate"] = True
        state["opening_candidate_until"] = now + OPENING_CANDIDATE_GRACE_S
    elif opening_pose and state.get("prestart") is not True:
        state["opening_candidate_until"] = now + OPENING_CANDIDATE_GRACE_S
    if (opening_ticks >= 2 and state.get("prestart") is not True
            and state.get("prestart_released") is not True):
        # The fixed pos(60,70) sprite is used by title, opening, clear and
        # game-over screens.  Require the pose to persist for two observations:
        # a real jump can transiently pass through the same quantized position,
        # while the fixed UI sprite is stable.  Those UI moments are exactly
        # when old movement streams must not leak into the next 7000cm attempt.
        # Enter remains active below and continues to advance the UI normally.
        state["prestart"] = True
        state["prestart_since"] = now
        state["prestart_cancel_sent"] = False
        # Only this confirmed fixed-UI phase may arm the x=10,y=60 restart
        # pose.  The same coordinates are also passed through by ordinary jump
        # arcs, so the pose alone must never re-enter lane initialization.
        state["restart_armed"] = True
        state["restart_armed_since"] = now
        # A persistent fixed pose is already unambiguous end-of-attempt
        # evidence: it is the game-over/title screen or the stage-2 intro.
        # Do not wait for the first x=10,y=60 gameplay frame to discard the
        # old stage-2 latch.  That frame lasts only a small fraction of the
        # quarter-second brain period and is easy to miss, after which the
        # next stage-1 run is misclassified as the previous stage 2.  The
        # cyan-loss latch still covers the few transition frames before this
        # confirmed fixed UI appears; once the UI is stable the attempt is
        # definitively over, so the protection has no remaining purpose.
        clear_attempt_state(state)
        state.pop("opening_candidate", None)
        state.pop("opening_candidate_until", None)
        state.pop("lane_init_active", None)
        state.pop("lane_init_since", None)
        state.pop("lane_init_cancel_sent", None)
        state.pop("lane_init_last_cancel", None)
        state.pop("lane_init_ready_ticks", None)

    # restart_digit_diff remains only a screenshot probe.  It is deliberately
    # not a behavioural restart edge: the leading digit cell moves/flickers
    # with variable-width HUD text, and live validation showed false digit6
    # rising edges during ordinary pre-boss play.  Confirmed fixed UI followed
    # by the first x=10,y=60 gameplay pose is the only restart edge.

    gameplay_start_pose = (
        type(player_x) in (int, float)
        and type(player_y) in (int, float)
        and float(player_x) <= GAMEPLAY_START_X_MAX
        and GAMEPLAY_START_Y_MIN <= float(player_y) <= GAMEPLAY_START_Y_MAX
    )
    arm_since = state.get("restart_armed_since")
    if (state.get("restart_armed") is True
            and (type(arm_since) not in (int, float)
                 or now - float(arm_since) > RESTART_ARM_MAX_S)):
        state.pop("restart_armed", None)
        state.pop("restart_armed_since", None)
    if gameplay_start_pose:
        # Most deaths happen before the distance leaves 6xxx, so digit6 alone
        # cannot be a restart edge.  The first live x=10,y=60 pose is reliable
        # restart evidence only immediately after the confirmed fixed UI pose;
        # without that bounded arm bit the same coordinates can recur in jump
        # noise and must not re-enter lane initialization.
        if (state.get("restart_armed") is True
                and state.get("gameplay_start_seen") is not True
                and state.get("lane_init_active") is not True):
            begin_lane_init(state, now)
        state["gameplay_start_seen"] = True
    else:
        state["gameplay_start_seen"] = False

    lane_init_active = state.get("lane_init_active") is True
    if lane_init_active:
        lane_since = state.get("lane_init_since")
        if type(lane_since) not in (int, float):
            lane_since = now
            state["lane_init_since"] = now
        lane_elapsed = now - float(lane_since)
        lane_ready = (
            type(player_y) in (int, float)
            and float(player_y) >= LANE_INIT_TARGET_Y
        )
        if lane_ready:
            ready_ticks = int(state.get("lane_init_ready_ticks") or 0) + 1
        else:
            ready_ticks = 0
        state["lane_init_ready_ticks"] = ready_ticks
        sustained_ready = (
            ready_ticks >= LANE_INIT_READY_TICKS
            and lane_elapsed >= LANE_INIT_MIN_S
        )
        if sustained_ready or lane_elapsed >= LANE_INIT_MAX_S:
            # Normally two consecutive bottom-lane screenshots end the descent
            # after the accelerated chord walk.  The wall-clock fallback only
            # prevents a missing skin probe from freezing the corner; it is not
            # the lane control mechanism itself.
            lane_init_active = False
            state.pop("lane_init_active", None)
            state.pop("lane_init_since", None)
            state.pop("lane_init_cancel_sent", None)
            state.pop("lane_init_last_cancel", None)
            state.pop("lane_init_ready_ticks", None)

    gameplay_actions: list[dict] = []

    if state.get("prestart") is True:
        prestart_since = state.get("prestart_since")
        if type(prestart_since) not in (int, float):
            prestart_since = now
            state["prestart_since"] = now
        if now - float(prestart_since) >= PRESTART_MAX_S:
            state.pop("prestart", None)
            state.pop("prestart_since", None)
            state.pop("prestart_cancel_sent", None)
            state.pop("prestart_last_cancel", None)
            # Do not immediately re-enter prestart while the same fixed pose
            # persists.  Otherwise the deadlock fallback itself deadlocks.
            # The release is cleared when the pose leaves, so a later genuine
            # game-over still gets full protection.
            state["prestart_released"] = True
        else:
            last_cancel = state.get("prestart_last_cancel")
            if (type(last_cancel) not in (int, float)
                    or now - float(last_cancel) >= 0.75):
                gameplay_actions.append(cancel_streams_action())
                state["prestart_last_cancel"] = now
                state["prestart_cancel_sent"] = True
            # No movement stream is started on fixed UI screens.  In particular,
            # an old Space pulse must not already be running when the next attempt
            # enters its first frame.  Cancellation repeats while prestart lasts:
            # a stream created just before death can otherwise finish starting or
            # be replaced after the one-shot cancel has already passed.
    elif state.get("opening_candidate") is True:
        # A single fixed-pose reading is ambiguous with a transient jump pose.
        # Suppress only new streams for that one tick; if it was gameplay, the
        # existing long-lived streams continue and almost no input is lost.
        pass
    elif lane_init_active:
        # Repeat the foreground cancel during the descent.  A normal jump
        # stream can otherwise be emitted in the narrow recognition gap just
        # before the fixed-UI/restart pose is read, and an eleven-second pulse
        # grid would outlive the whole lane correction.  Return is inert in
        # gameplay but, through the adapter contract, kills every background
        # movement process before the tap itself.
        last_cancel = state.get("lane_init_last_cancel")
        if (type(last_cancel) not in (int, float)
                or now - float(last_cancel) >= 0.75):
            gameplay_actions.append(cancel_streams_action())
            state["lane_init_last_cancel"] = now
            state["lane_init_cancel_sent"] = True
        gameplay_actions.append({
            "type": "tap_seq",
            "keys": list(DOWN_KEYS),
            "hold_ms": VERTICAL_HOLD_MS,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        })
        if type(player_x) in (int, float):
            horizontal = None
            if player_x < LANE_INIT_X - 6:
                horizontal = RIGHT_KEYS
            elif player_x > LANE_INIT_X + 6:
                horizontal = LEFT_KEYS
            if horizontal is not None:
                gameplay_actions.append({
                    "type": "tap_seq",
                    "keys": list(horizontal),
                    "hold_ms": HORIZONTAL_HOLD_MS,
                    "gap_ms": 0,
                    "count": 1,
                    "background": True,
                })
    elif stage2:
        for key in STAGE1_ATTEMPT_STATE_KEYS:
            state.pop(key, None)
        stage2_target_x = STAGE2_NORMAL_X
        # _select_approach_digit uses None as the no-confidence sentinel when
        # either the best bitmap is too dirty or the runner-up is too close.
        # The diff alone still identifies that nearest wrong digit, so it must
        # never feed the irreversible pre-climb latch without a selected digit.
        approach_detected = (
            probes.get("distance_approach_digit") is not None
            and type(probes.get("distance_approach_diff")) in (int, float)
            and probes["distance_approach_diff"] <= DISTANCE_FINISH_HAMMING_MAX
        )
        approach_hits = int(state.get("stage2_preclimb_hits") or 0)
        approach_hits = approach_hits + 1 if approach_detected else 0
        state["stage2_preclimb_hits"] = approach_hits
        preclimb_started = False
        if (state.get("stage2_preclimb") is not True
                and approach_hits >= STAGE2_PRECLIMB_CONFIRM_TICKS):
            state["stage2_preclimb"] = True
            preclimb_started = True
        preclimb = state.get("stage2_preclimb") is True
        # Once the vertical stream has switched from Down to Up it must not
        # oscillate back: the adapter intentionally treats disjoint key sets as
        # independent streams, so a reverse transition would leave both held.
        # The latch therefore persists until death/stage transition clears it.
        # While it is active, enemy-crossing targets are eventually disabled
        # and the runner returns to x=10.  Moving far right makes the moving
        # toilet arrive earlier in x before the climb is ready; local
        # validation of that alternative reproduced the toilet-overshoot
        # soft-lock.  The 500-399cm portion still has enough time for a
        # collision-skipping crossing and return.  Correct-font production
        # digits now separate 3 from 5 with margin, so a recognized digit 3
        # is the normal cutoff.  Missing probes are not countdown evidence:
        # one-frame digit loss is common during sprite overlap, and treating
        # two misses as 399 disabled avoidance while the runner was still in
        # the dangerous 4xx range.  The twelve-miss fallback only bounds a
        # persistently corrupt digit cell.  The combined finish bitmap is not
        # a position cutoff: even the 4xx/blank cells keep a small digit-1
        # fragment inside the legacy hamming threshold.
        approach_digit = probes.get("distance_approach_digit")
        if preclimb and approach_digit == 4:
            state["stage2_preclimb_digit4_seen"] = True
            state["stage2_preclimb_digit4_missing"] = 0
        elif preclimb and state.get("stage2_preclimb_digit4_seen") is True:
            missing = min(
                int(state.get("stage2_preclimb_digit4_missing") or 0) + 1,
                STAGE2_PRECLIMB_DIGIT4_MISSING_LOCK_TICKS,
            )
            state["stage2_preclimb_digit4_missing"] = missing
        digit4_seen = state.get("stage2_preclimb_digit4_seen") is True
        digit4_missing = int(state.get("stage2_preclimb_digit4_missing") or 0)
        position_locked = state.get("stage2_preclimb_position_locked") is True
        if preclimb and not position_locked:
            # The cutoff is a one-way state transition, not a property of the
            # current frame.  Correct-font digit 3 is reliable, but the small
            # red cell often becomes unreadable again in the 2xx range while
            # sprites overlap it.  Recomputing the cutoff from those missing
            # frames re-enabled enemy crossing for up to twelve ticks and was
            # observed carrying the runner back to x~185 immediately before
            # the moving-toilet cancel.  Once digit 3 (or the bounded corrupt-
            # digit fallback) closes the crossing window, it therefore stays
            # closed until the per-attempt state is cleared.
            # Digit 5 (and a transient missing probe) is still before the
            # dangerous 4xx window, not evidence that it has already ended.
            # Locking merely because the first sampled digit was not 4 disables
            # the entire enemy-crossing behaviour in the common case where the
            # two-tick preclimb latch starts at 5xx or during sprite overlap.
            # Only the smaller digit 3 is a monotonic cutoff before digit 4 has
            # been seen; the sustained-miss fallback remains bounded to the
            # case where digit 4 was recognized at least once.
            position_locked = (
                approach_digit == 3
                or (digit4_seen and digit4_missing >= STAGE2_PRECLIMB_DIGIT4_MISSING_LOCK_TICKS)
            )
            if position_locked:
                state["stage2_preclimb_position_locked"] = True
        preclimb_position_locked = preclimb and position_locked
        if not preclimb_position_locked:
            avoidance_target = stage2_avoidance_target(
                probes, player_x, preclimb_window=preclimb)
            if avoidance_target is not None:
                if preclimb:
                    avoidance_target = min(avoidance_target, STAGE2_PRECLIMB_MAX_X)
                stage2_target_x = max(stage2_target_x, avoidance_target)
        vertical_keys = UP_KEYS if preclimb else DOWN_KEYS
        # The finish cancel must account for the residual jump arc.  Vertical
        # input is inert while airborne, so a positive y delta is direct
        # evidence that the sprite is in the descending half of the arc.  It is
        # accepted only after the pre-climb latch: before that point a grounded
        # Down stream can produce the same positive delta without proving the
        # jump phase.  The delta is large relative to half-pixel probe
        # quantization but small relative to the ten or more pixels crossed in a
        # 250ms brain tick at software-rendered speed.
        previous_player_y = state.get("stage2_player_y_prev")
        jump_descending = (
            preclimb
            and type(player_y) in (int, float)
            and type(previous_player_y) in (int, float)
            and float(player_y) > float(previous_player_y) + STAGE2_JUMP_DESCENT_MIN_DELTA
        )
        state["stage2_jump_descending"] = jump_descending
        if type(player_y) in (int, float):
            state["stage2_player_y_prev"] = float(player_y)
        if red_hud:
            state["stage2_red_last_seen"] = now
            # The leading 2 first appears at 299cm and the moving toilet
            # activates at 280cm.  Its exact sprite x, not this digit alone,
            # decides when the protected jump chain is cancelled below: the
            # fixed frame count otherwise depends too strongly on software
            # rendering speed and on where the current jump arc happens to be.
            # The combined finish bitmap cannot be used here: even 4xx/blank
            # cells retain a small digit-1 fragment inside the legacy hamming
            # threshold, so it latches at the 500cm warning and starts the
            # probe-loss fallback several seconds before the moving toilet
            # exists.  Digit 2 is distinct in correct-font production captures;
            # the large exact-fill toilet sprite is an independent unambiguous
            # activation signal when it is visible.
            if (probes.get("distance_finish_digit2_diff", 999) <= DISTANCE_FINISH_HAMMING_MAX
                    or probes["stage2_toilet"] >= STAGE2_TOILET_MIN):
                state["stage2_finish"] = True
                if type(state.get("stage2_finish_since")) not in (int, float):
                    state["stage2_finish_since"] = now
        elif (type(state.get("stage2_red_last_seen")) in (int, float)
                and now - float(state["stage2_red_last_seen"]) > 4.0):
            # Red distance text is persistent during this phase.  A long
            # absence means death/clear/transition rather than a one-frame
            # classification miss, so do not keep the next attempt grounded.
            for key in STAGE2_ATTEMPT_STATE_KEYS:
                state.pop(key, None)

        if state.get("stage2_finish") is True:
            finish_since = state.get("stage2_finish_since")
            if type(finish_since) not in (int, float):
                finish_since = now
                state["stage2_finish_since"] = now
            finish_elapsed = now - float(finish_since)
            toilet_x = probes.get("stage2_toilet_x")
            enemy_blocked = stage2_finish_enemy_blocked(probes, player_x)
            enemy_wait_x = (
                STAGE2_TOILET_ENEMY_DESCEND_WAIT_X
                if state.get("stage2_jump_descending") is True
                else STAGE2_TOILET_ENEMY_ASCEND_WAIT_X
            )
            toilet_close = (
                type(toilet_x) in (int, float)
                and float(toilet_x) <= STAGE2_TOILET_CANCEL_X
                and (not enemy_blocked or float(toilet_x) <= enemy_wait_x)
            )
            finish_cancelled = state.get("stage2_cancel_sent") is True
            finish_cancel_ready = (
                finish_cancelled
                or toilet_close
                or finish_elapsed >= STAGE2_FINISH_FALLBACK_S
            )
            if not finish_cancel_ready:
                # Keep the collision-skipping jump chain alive while the
                # toilet crosses most of the screen.  Once pre-climb has
                # started, Shift is deliberately absent: enemies and the toilet
                # slow down together, while the runner's input speed does not.
                if preclimb_started:
                    gameplay_actions.append(cancel_streams_action())
                gameplay_actions.extend(continuous_run_actions(
                    player_x, target_x=stage2_target_x, vertical_keys=vertical_keys,
                    shift_enabled=not preclimb))
            else:
                if not finish_cancelled:
                    gameplay_actions.append(cancel_streams_action())
                    state["stage2_cancel_sent"] = True
                # Cancellation is a one-way transition within the attempt.  The
                # enemy/threshold probes continue to move after the first
                # cancel, and the live harness showed toilet_close becoming
                # false again one tick later when a congested enemy kept the
                # wait threshold active.  Re-entering the branch above then
                # emitted a fresh Space stream after cancellation; because
                # vertical input is ignored while that jump arc is active, the
                # runner oscillated in y and the moving toilet passed underneath.
                # Never revive the protective jump chain after cancellation:
                # the toilet already traverses every x position by itself, so
                # the only remaining required input is the high-lane Up climb.
                # Do not restart Shift after the finish cancel.  Acceleration
                # saves a little morePower, but the final few hundred centimeters
                # are exactly where a slower toilet/enemy clock buys additional
                # brain observations and horizontal-crossing margin.  That power
                # cost is bounded by the short finish window, while a collision
                # loses the whole run.
                # The stage-2 toilet collision band is high (y=24, with upward
                # movement clamped at y=20).  Keep Up held in an independent
                # bounded stream; it is inert while the final jump arc finishes
                # and then moves the runner into that band.  No Space or
                # horizontal input is included: the moving toilet traverses
                # every x position by itself.
                gameplay_actions.append({
                    "type": "tap_seq",
                    "keys": list(UP_KEYS),
                    "hold_ms": FINISH_UP_HOLD_MS,
                    "gap_ms": 0,
                    "count": 1,
                    "background": True,
                })
        else:
            state.pop("stage2_finish_since", None)
            if preclimb_started:
                gameplay_actions.append(cancel_streams_action())
            gameplay_actions.extend(continuous_run_actions(
                player_x, target_x=stage2_target_x, vertical_keys=vertical_keys,
                shift_enabled=not preclimb))
    else:
        for key in STAGE2_ATTEMPT_STATE_KEYS:
            state.pop(key, None)
        # In stage 1 the distance is clamped at 500cm and the toilet is fixed
        # at x=260,y=90.  The red HUD itself is therefore a stable finish
        # signal; the gray sprite is only a secondary visual confirmation.
        if red_hud or probes["stage1_toilet"] >= STAGE1_TOILET_MIN:
            state["stage1_finish"] = True
            state["stage1_red_last_seen"] = now
            if type(state.get("stage1_finish_since")) not in (int, float):
                state["stage1_finish_since"] = now
        elif (type(state.get("stage1_red_last_seen")) in (int, float)
                and now - float(state["stage1_red_last_seen"]) > 4.0):
            for key in STAGE1_ATTEMPT_STATE_KEYS:
                state.pop(key, None)

        if state.get("stage1_finish") is True:
            finish_since = state.get("stage1_finish_since")
            if type(finish_since) not in (int, float):
                finish_since = now
                state["stage1_finish_since"] = now
            finish_elapsed = now - float(finish_since)
            detected_x = type(player_x) in (int, float)
            # Horizontal movement remains available during a jump.  Use the
            # protected finish arc itself to move toward the fixed toilet, and
            # cancel only after the runner is horizontally beyond the boss's
            # collision reach.  Missing detection or stuck horizontal input
            # eventually falls back to the old time-only behaviour rather than
            # deadlocking the corner.  Once cancellation has started it is
            # terminal: post-cancel horizontal correction must be allowed to
            # cross the pre-cancel safety threshold while centering on x=260.
            boss_clear = (
                detected_x and float(player_x) >= STAGE1_FINISH_BOSS_SAFE_X
            ) or finish_elapsed >= STAGE1_FINISH_MAX_AIRBORNE_S
            if detected_x and not stage1_finish_enemy_blocked(probes, player_x):
                enemy_clear_ticks = min(
                    int(state.get("stage1_enemy_clear_ticks") or 0) + 1,
                    STAGE1_FINISH_ENEMY_CLEAR_TICKS,
                )
            else:
                # Missing player evidence is not treated as a clear playfield:
                # the same capture problem often means enemy evidence is
                # incomplete too, so the fixed ten-second grace remains the
                # fail-closed behaviour.
                enemy_clear_ticks = 0
            state["stage1_enemy_clear_ticks"] = enemy_clear_ticks
            enemies_proven_clear = enemy_clear_ticks >= STAGE1_FINISH_ENEMY_CLEAR_TICKS
            if (state.get("stage1_cancel_sent") is not True
                    and ((finish_elapsed < STAGE1_FINISH_JUMP_CLEAR_S and not enemies_proven_clear)
                         or not boss_clear)):
                gameplay_actions.extend(
                    finish_approach_actions(player_x, player_y)
                )
            else:
                if state.get("stage1_cancel_sent") is not True:
                    gameplay_actions.append(cancel_streams_action())
                    state["stage1_cancel_sent"] = True
                # Normal play intentionally uses the safer bottom lane, so the
                # finish must climb back through the fixed toilet's y=90 collision
                # band.  Up is bounded and independent; unlike the cancelled Down
                # stream, it becomes effective as soon as the final jump lands.
                # It starts only once horizontal detection is inside the fixed
                # toilet's x band: otherwise the runner would pass the whole
                # vertical band before reaching x=245 and then wait uselessly at
                # the ceiling.  Missing player detection keeps the previous
                # optimistic fallback rather than deadlocking the finish.
                detected = type(player_x) in (int, float)
                if detected:
                    state.pop("stage1_x_missing_ticks", None)
                    horizontal_aligned = (
                        FINISH_TOILET_X_MIN <= player_x <= FINISH_TOILET_X_MAX
                    )
                else:
                    # docich#8736 item10: 1 tick の欠測で楽観フォールバックすると
                    # 帯外のまま UP が発火し、再検出されてもキー非重複で解除されず
                    # 左端から天井へ張り付く。1 tick の欠測では発火せず連続欠測でだけ
                    # 従来の楽観フォールバック (デッドロック回避) を効かせる。
                    missing = int(state.get("stage1_x_missing_ticks") or 0) + 1
                    state["stage1_x_missing_ticks"] = missing
                    horizontal_aligned = missing >= 2
                if (detected and not horizontal_aligned
                        and state.pop("stage1_finish_up_fired", None)):
                    # 帯外で再検出されたら進行中の UP をキャンセルする。
                    # Enter は gameplay 中で inert な前景入力で、全背景ストリームを
                    # 止める。水平補正は同 tick に後続で再発行される。
                    gameplay_actions.append(cancel_streams_action())
                if horizontal_aligned:
                    state["stage1_finish_up_fired"] = True
                    gameplay_actions.append({
                        "type": "tap_seq",
                        "keys": list(UP_KEYS),
                        "hold_ms": FINISH_UP_HOLD_MS,
                        "gap_ms": 0,
                        "count": 1,
                        "background": True,
                    })
                # Grounded at the original y=60 the vertical margin is 20px, so
                # the fixed toilet can be hit from x=245..274 while passing that
                # band.  Normal stage-1 play now rides the protected jump chain
                # toward that same x, so this correction is normally only a
                # small centering nudge rather than a grounded boss crossing.
                if type(player_x) in (int, float):
                    horizontal = None
                    if player_x < FINISH_TOILET_X_MIN:
                        horizontal = RIGHT_KEYS
                    elif player_x > FINISH_TOILET_X_MAX:
                        horizontal = LEFT_KEYS
                    if horizontal is not None:
                        gameplay_actions.append({
                            "type": "tap_seq",
                            "keys": list(horizontal),
                            "hold_ms": FINISH_HORIZONTAL_HOLD_MS,
                            "gap_ms": 0,
                            "count": 1,
                            "background": True,
                        })
        else:
            # Title, intro, clear, game-over and normal stage-1 play all use
            # the same movement script.  Enter is a separate non-repeated
            # action below; embedding it in the continuous movement stream
            # would press it dozens of times and skip whole screens.
            gameplay_actions.extend(continuous_run_actions(player_x))
            for key in STAGE1_ATTEMPT_STATE_KEYS:
                state.pop(key, None)

    enter = enter_action(state, now)
    actions = ([enter] if enter is not None else []) + list(gameplay_actions)

    save_state(path, state)
    return actions, state

def main() -> int:
    try:
        raw = sys.stdin.read()
        obs = json.loads(raw)
        if not isinstance(obs, dict):
            raise ValueError("observation is not an object")
        if not isinstance(obs.get("game"), str) or not obs.get("game"):
            raise ValueError("observation game is missing")
        actions, _state = decide(obs)
        print(json.dumps({"actions": actions}, ensure_ascii=False, separators=(",", ":")))
        return 0
    except Exception:
        # CommandBrain treats nonzero output as a bounded no-action cycle.
        # No exception text is printed: it can contain local paths, which are
        # not useful gameplay diagnostics and must not enter broadcast logs.
        print(json.dumps({"actions": []}, separators=(",", ":")))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
