# AAA garment build protocol (Marvelous Designer MCP)

Model-facing working protocol for Claude and Codex. Follow it in order; every phase ends with a
readback and, from phase 4 on, a visual check. Numbers are defaults — the target profile (phase 0)
overrides them. Many native semantics are still being verified live: trust readbacks and images, not
call return values.

## 0. Target profile (agree before building)
- Garment, style references, avatar/size, layering (e.g. shirt under jacket).
- Use: real-time (single detailed mesh) or cinematic (cloth cache). No LOD chain and no texture baking
  are part of this protocol.
- Engine and units: UE5 = cm, Z-up; Unity = m, Y-up. MD API is always **mm**.
- Budgets: triangle count of the final mesh, fabric texture set (BaseColor, Normal, Roughness/Metal,
  Opacity) as authored materials, texel density, UV padding (≥ 8 px at target resolution).

## 1. Session start
1. `md_system_info`, `md_state_get` (keep `document_id` + `observation_id`), `md_bridge_status`.
2. Work on a copy: `md_checkpoint_create` under `artifacts/<garment>/` before every risky phase.
3. Re-read `md_state_get` after every mutation; never reuse a stale `expected_observation`.

## 2. Avatar and arrangement
1. `md_avatar_list` / `md_avatar_import` (AVT) or `md_import_mesh` (`object_type` avatar/collision/trim).
   Collision and trim imports append (`append` default true) — without it MD replaced the avatar; a plain
   `avatar` import replaces unless `append:true`. Check `avatar_names_before/after`.
2. `md_arrangement_list` — points can be empty; then pieces must be placed manually and will fall.
3. Skin offset/friction via `md_avatar_set` (thin garments: small offset, e.g. 2–3 mm).
4. Arrangement points follow CLO's own block mapping (MD `Preset/Modular/PatternerBlockArrangement.json`):
   body front/back `Body_Front_Center_3` / `Body_Back_Center_3` (level 3, not 2 — level-2 starts pieces too
   high), sleeves `Arm_Outside_2_L/R`, collar `Neck_R`, waistband `Body_Front_Waist`, cuffs
   `Wrist_Outside_L/R`, skirt/legs `Leg_Skirt_Front/Back`. `md_arrangement_set` with `position_native` only
   changes metadata; `arrangement_index` re-places the piece using the point's defaults.

## 3. Pattern drafting (2D, mm, y up)
- Block from measurements: `md_pattern_block` (tshirt, fitted_bodice, pencil_skirt, a_line_skirt, trousers)
  drafts a checked plan (outlines with darts, line indices, seam directions, arrangement points, fabric, coarse
  drape) from given measurements or `measure_avatar:true` (the scene's avatar). Read `checks`, `assumptions` and
  `<prefix>-plan.json`, then `start:true` (recipe, poll `md_recipe_get`). Default plan options open an empty
  project and import FV2.1; `options.scene_setup:false` builds into the current scene. Refine afterwards as below.
- One `md_pattern_create` per piece. `kind:"corner"` at every seam junction, notch-relevant point and
  wherever a point must sew to two different counterparts; `kind:"spline"` for curves (necklines,
  armholes, sleeve caps, crotch curves) with **≥ 4 interior spline points**. Never repeat the first point.
- Addressable line `i` runs from straight point `i` to the next straight point (spline points are absorbed).
- Mirror halves with `md_pattern_symmetry` (default `mode:"copy_and_flip"` returns the new index, so the
  copy stays sewable; `symmetry_linked` returns none).
- Refine with `md_pattern_point_move` (default `frame:"absolute"` = the pattern_create frame; converted to
  MD's native frame). The resulting outline is validated first (no self-intersection, spikes < 5°, winding
  flip, far targets without `allow_far`) because an invalid outline opens a **blocking** MD dialog
  ("Pattern Boundary is intersected while meshing"). Read every piece back with `md_pattern_get`.
- Match seam lengths (`md_pattern_get` line lengths): equal within 1 mm unless ease is intended
  (sleeve cap ease 2–4 %, gathered edges per design). MD's spline lines measure like a natural cubic
  spline through the points with chord-length parameterisation (≤ 0.003 % on live curves) — predict curve
  lengths that way before creating the piece.
- Shoulders: use a realistic slope (≈ 18–24° from the high shoulder point) and armhole depth for the
  avatar. Flat shoulders (≈ 11°) look fine on short sleeves but show as horizontal/diagonal folds across
  the upper back once sleeves are long and heavy.
- Darts into an existing piece: `md_pattern_dart` (straight, unsewn outline line; position, width, depth; the
  legs are sewn and every other seam position is re-computed). Pleats: `md_pattern_pleats` (fold lines with knife
  or box angles), fold angle/strength of inner lines: `md_internal_line_fold`. All three use the pattern-JSON round
  trip (recovery saved, drape reset, original fabrics restored from .zfab backups): apply before draping.
- Other inner lines: `md_internal_line_create` (points must lie on the pattern and must not
  cross; checked before the native call). Seam fold angle/strength and single button heads/buttonholes:
  `md_pattern_json_edit` (typed operations, validated before the import, recovery saved, read back by a
  fresh export). It replaces the scene (drape and arrangement reset, graphics refused), so use it on flat
  pieces before draping, graphics and physics. Imported button heads come before all patterns in MD's
  trim-inclusive index space (graphics then address the heads: "not a real pattern"; physics are not
  restored), hence `accept_button_index_shift:true`; prefer `md_button_pairs` for pairs on sewn flat pieces.
  Notches and seam allowances are CLO-only 2D CAD features (not in MD); the round trip keeps their (empty) lists.

## 4. Sewing
- `md_sewing_create` (whole lines) or `md_sewing_create_segment` (lines ↔ internal shapes).
- Direction: two counter-clockwise pieces sewn face to face → `direction_a:true, direction_b:false`.
- Never sew a line to itself (MD opens a blocking dialog). Afterwards: every piece must have ≥ 1 seam
  (`md_objects_query object_type:"sewing"`), mirrored pieces equal seam counts.
- Line indices: `md_pattern_diagram` draws all pieces with the native line index on every outline line
  (`cK.L` = inner shape child K, line L), seam group tags and direction chevrons; read it before choosing
  `line_a`/`line_b`. Before draping run `md_sewing_check`: fix every `twisted_seam` and unintended
  `length_mismatch`; `open_edge`/`orphan_pattern` only where intended (hems, openings). Both are 2D checks
  (no drape or fit claim).
- MD has no seam-delete API. `md_sewing_remove` (group indices or `between_patterns`) drops seam groups via
  a pattern-JSON round trip: recovery saved first, readable physics restored, but the 3D drape is reset to the
  arrangement points, a default fabric can be prepended, write-only flags reset — use it before draping.
  It refuses documents with buttons (see above).

## 5. Placement and first drape
1. `md_arrangement_set` (`arrangement_index` from `md_arrangement_list`, `Curved` for wrap-around pieces;
   `orientation_native`/`position_native` are MD's undocumented native integers — leave them unset unless needed).
2. Fabrics: `md_fabric_add` (ZFAB/JFAB per material: shell, lining, rib, interfacing), `md_fabric_assign`.
   Physics per material: `md_fabric_physics_get`, `md_fabric_physics` (`set`/`create`: weight, thickness,
   stretch/bending weft/warp, buckling, friction, damping, width, shrinkage, render face values); CLO-SET fabrics
   are protected (`protected_fabric`): create an own fabric with `look_from_fabric_index` instead.
3. Coarse settings: `md_pattern_physics_set all_patterns particle_distance_mm:20`; multi-layer garments:
   inner layer 0, outer layers 1..n (`layer`), extra collision thickness for heavy fabrics.
4. `md_simulation_settings_set` (quality `normal`), then `md_simulation_run` (e.g. `total_steps` 3000,
   `chunk_steps` 150, `settle_threshold_mm` 1, `probe_every_chunks` 2). Multi-piece jackets needed ~5,000
   steps at 10 mm to come to rest — always stop on convergence, not on a fixed step count. Convergence uses a cheap garment-only OBJ probe
   (`GetClothPositions` never fills its list in MD 2026.1.149 and 2026.1.219); on fine meshes set `probe_every_chunks` 2–3
   to export less often (each probe interval then spans N chunks — conservative). Partial results report
   `steps_completed` — continue, never blindly repeat a mutation after a timeout (`md_job_get` first).
5. Fit: `md_fit_map` (strain against the 2D pattern and clearance to the body, hotspots by body region, two
   heatmaps; optional gates such as `max_p95_strain_pct`). Geometric evidence only; images stay the acceptance.
   Long steps report `notifications/progress` when the client asks; cancelling the call cancels the job.
6. `md_view_capture3d` (`front, back, left, right, three_quarter_left, three_quarter_right`; MD-rendered,
   no window repaint needed; `md_view_refresh` repaints the 3D/property windows for window captures, MD has no
   2D-window repaint) and inspect:
   twisted or crossing seams, pieces inside the body, flipped faces, gaps, stretched areas. Fix in 2D and repeat.

## 6. Construction details
Inventory first: `md_trim_styles_list` (buttons, buttonholes, trims, topstitch, zippers, graphics;
`empty_categories` lists what the scene has no style for).
- Edges (`md_pattern_edge_set`, one line via `line_index` or every line via explicit `all_lines:true`):
  - elastic waistbands/cuffs: `elastic:{enabled, strength, strength_ratio | total_length_mm, segment_length_mm}`
    (ratio and total length are coupled — give one);
  - gathers: not settable through the API in MD 2026.1.219 (all shirring setters are no-ops) — use MD's UI;
  - bonded/taped seams: `seam_taping:{enabled, width_mm}`.
  These setters have **no getter**: results are `observed`; check the drape image (and the optional
  pattern-JSON diff observation) after the next simulation.
- Topstitch: `md_topstitch_styles_list`, `md_topstitch_add` (per line or seam group).
- Button closures: `md_button_pairs` (MD 2026.1.219). Live-proven recipe (jacket v3,
  `scripts/make_jacket_recipe.py`):
  1. Extend both fronts by the placket width (e.g. 20 mm) beyond CF; buttons and holes then sit on CF
     (`edge_offset_mm` = placket width). Women's closure: buttons on the left front, holes on the right.
  2. Before arranging: set both fronts to `shape_style:"Flat"` (`md_arrangement_set`; new pieces default to
     Curved, which `place` refuses) and connect them with a **tack** — a 6 mm open internal line on each front
     at the top button position, sewn together with `md_sewing_create_segment` (`child_a`/`child_b`). The
     pairs API requires the pieces to be sewn; the tack is the point the fastened top pair joins anyway and
     stays hidden under the button. Do not use a removable seam (`md_sewing_remove` refuses scenes with buttons).
  3. `md_button_pairs action:"place"` with `distances_mm` from the neck end (≈ 110 mm spacing; 140 mm gaped).
  4. Arrange (Curved, `arrangement_index`), start the hole side 25 mm further out (`position_native` offset)
     and `md_arrangement_tools action:"redrape"` (position metadata alone does not move pieces).
  5. Drape open first (pockets settle), then button up from the top: Front with holes on layer 1, then
     `fasten` with a growing reach (60 → 120 → 200 → 400 mm) and 400 steps of drape after each. Fastening all
     at once let the lower fronts cross; fastening before the first drape hid the button heads under the
     hole side. `fasten` reports `not_fastened.reasons` (e.g. TOO_FAR) when pairs stay open.
  6. Collapse the layer, settle; `set_style_color` with `button_head`/`button_thread`/`button_all`
     (head and thread are set separately; MD ignores mesh index -1) and `buttonhole`.
  Single button heads/buttonholes on flat pieces: `md_pattern_json_edit` (MD's single-item API is a no-op in
  2026.1.219 and is not offered).
- Prints/logos: `md_graphic_add` (workspace image → style → placement, center + width/height mm, angle,
  face, same frames as buttons), `md_graphic_list`, `md_graphic_set` (position, size, color 0..255, name,
  locks), `md_graphic_remove` (`pattern_and_browser` / `pattern_only` / `browser_only`).
- Zippers: the API cannot create a zipper along pattern lines (draw it with MD's zipper tool). Afterwards
  `md_zipper_styles_get` / `md_zipper_style_set` (asset/function/teeth type, teeth width, weight, tape
  thickness, part files) and `md_zipper_part_register` (custom slider/puller/teeth/stopper meshes from OBJ;
  an import, not an export).
- Material look: `md_fabric_material_set` (face 0 only), textures via `md_fabric_texture_set`;
  read back with `md_fabric_material_get` (material JSON/texture transforms address the Object Browser
  index — resolved by fabric name because unused fabrics are not listed; see `object_index_resolution`).
- Physical tweaks per piece: shrinkage, grain direction, solidify/strengthen for collars, cuffs, waistbands
  (`md_pattern_physics_set`).

## 7. Final drape
1. Collapse trims/layers to `layer:0`, set `particle_distance_mm` 5 (hero close-ups 3–4).
2. `md_simulation_run` until settled (`settle_threshold_mm` ≤ 0.5), then `md_view_capture3d` again.
   MD tints strengthened pieces orange in the 3D view: `md_view_display action:"toggle" color_option:"all"
   show:false` before final captures (hiding `strengthen` alone keeps the tint).
3. Optional: freeze settled pieces (`freeze:true`, write-only — checkpoint first).
4. `md_checkpoint_create` (ZPRJ) as the editable master.

## 8. UV and textures
1. `md_uv_reset_2d` (UVs follow the flat pattern = undistorted), `md_uv_pack` with fixed scale ratio and
   padding; hero assets: `md_uv_udim`. `md_uv_pack` reads the real UV range from a staged OBJ export
   (`all_uvs_within_unit_tile`, `exported_uv_range`); the `GetPatternUVSpace` bbox is only a labeled heuristic.
2. Textures stay authored fabric/graphic materials. Texture baking (`texture_bake`) is **not** part of this
   protocol; use it only if a target profile explicitly asks for it.

## 9. Exports
- Detailed final mesh: `md_export_obj` or `md_export_fbx` with `thin:true`, `unified_uv:true`;
  keep a welded and an unwelded variant. Without baking a unified-UV FBX carries no texture maps (a clean
  0..1 layout for texturing); a second FBX with `unified_uv:false` references MD's tiling fabric maps
  (base colour, normal as Non-Color) copied next to it.
- Engine: `md_export_fbx` (scale/axes per profile), USD for UE Chaos Cloth: `md_export_usd`
  (`export_simulation_data`), cinematic cache: `md_export_alembic` (after `md_animation_record`).
- FBX: MD writes millimetre values but always declares centimetres (`UnitScaleFactor 1`); the default
  `scale 0.1` therefore writes true size. Check `physical_dimensions_m` in the result.
- USD: `meters_per_unit 0.001` (mm) imports at true size with textures and colour spaces intact.
- OBJ: geometry and UVs only — MD writes no texture maps into the MTL without baking (except the recoloured
  maps of `diffuse_color_combined` and the `opacity_map`).
- Variants: `patterns` (OBJ subset of named pieces; trims with `include_trims`), `include_inner_shapes`,
  `metadata` (OBJ), `include_camera` (FBX). Colorways-in-one-file, lights and translation have no effect in MD
  2026.1.219 and are not offered.
- Alembic: no unit metadata; `scale` 0.001 (default) writes metres, 0.1 centimetres. An imported animated
  avatar is always written into the cache (`body<id>` next to the garment `cloth_parent`).
- `md_quality_check` judges slivers on cloth only; MD library trims (the default button mesh has ~17 %
  slivers) are reported as a warning with counts — replace them with game-ready trims for close-ups.
- Every export: `md_quality_check` with `profile {"preset":"aaa_game_asset"}` (per-material UV overlap,
  mirrored UVs, texel density spread between pieces, slivers, utilisation) and
  `md_target_import_check` (fresh Blender import: metric size, Z-up, UVs, materials, textures).

## 10. Animation (cloth cache)
1. Animated avatar as Alembic: `md_project_manage action:"import_alembic"` with the file's real unit
   (`unit`); arrangement-point fitting and the fitting suit stay off by default (fitting a non A/T-pose avatar
   opened a blocking message box). The import **replaces** the avatar (`avatar_replaced` in the result); the
   rest pose must match the avatar the garment was draped on (`acceptance/make_animated_avatar.py` builds a
   fixture from the scene's own avatar FBX, baking the skinned pose).
2. `md_animation_timeline action:"get"` (frame range), `md_animation_record` (start/end frame),
   `md_animation_timeline action:"export_video"` (.mov H.264), `md_export_alembic`.
3. Verify with `md_target_import_check` on the `.abc` and with captures at the last frame.

## 11. Hand-off (outside MD, optional)
Clean-up/retopology on the flat pattern and projection onto the drape (AC9 principle) via the Blender MCP
when the target needs it — no LOD chain and no texture bake in this protocol. A retopologised garment comes back
as cloth with `md_import_mesh object_type:"garment"` (OBJ; one pattern traced per UV island, kept in its 3D
shape, unsewn: sew and simulate again).

## Rules
- Indices shift after `md_pattern_delete`, and MD 2026.1.149 may rewrite the `native_uuid` of every
  surviving pattern into a short id — use the delete result's `native_uuid_after` (or re-read
  `md_state_get`) before the next guarded call; continuity is name + geometry, not uuid.
- Reopening a checkpoint: MD prunes fabrics no pattern uses on save; `pruned_unused_fabrics` reports them
  (not a failure). Any other difference fails with `field_diffs`.
- A reload reorders a pattern's child shapes (base line ↔ inner shapes): inner-shape child indices are not
  stable across save/reopen — re-read them before segment sewing on a reopened project.
- Any call that would leave an invalid outline or degenerate seam can open a blocking MD dialog; the
  pre-validations exist for that reason — do not bypass them with `frame:"native"` guesses.
- A timeout does not stop MD's native work: read state, then decide. If MD shows a modal box, `md_ui_inspect`
  lists it with texts, buttons and a fingerprint (texts are often not exposed to Accessibility);
  `md_ui_dialog_answer` closes it with `action:"escape"` (Cancel) or presses a named button — anything but
  Cancel or the sole OK of a notice needs `confirm:true`. Then the late result resolves the job.
- Images (`md_view_capture3d`) are the acceptance criterion for drape quality; numbers alone are not.
