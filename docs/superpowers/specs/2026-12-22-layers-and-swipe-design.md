# Stacked result layers and swipe compare

Status: approved 2026-12-22. Stacked layers are built; Compare has its plan (`plans/2026-12-23-swipe-compare.md`).

Planning and review turned up five corrections, listed at the end.

Items marked **(my call)** were not asked for or decided in conversation. They are proposals to accept or change.

## Why

TerraX shows one result on the map at a time. Opening another tool clears the last result, and a new run replaces it. You cannot put forest loss next to terrain, compare two dates, or check a result against the satellite picture beneath it.

GeoLibre keeps every dataset as a layer and lets you swipe between two of them. This design brings those two ideas to TerraX, in TerraX's own look.

## Goals

1. Results stay on the map as layers when another tool opens or runs.
2. Each layer can be shown, hidden, reordered, faded, renamed, zoomed to and removed.
3. A slider compares any two result layers, or one layer with the base map alone.

## Not in this design

- Saving layers in projects, adding your own files straight to the map, and GeoLibre export. These come later and build on this.
- Plugins, SQL, story maps, 3D and new analysis tools.
- Any change to how results are computed, or to their reports.

It has failed if the map can mislead: colours that do not match the visible legend, or two layers whose identity is unclear.

## How it works today

- `App.tsx` holds one `output`: the open tool's report and map. `openTool` sets it to `null`, and so do the tools when a new file is loaded or a run fails.
- `MapPanel.tsx` passes one `image` and one `geojson` to `MapController`, which draws them in the fixed slots `image` and `features`.
- The Layers menu has one on/off box and one opacity slider for the result, then its legend.
- Residential plot has its own swipe over two pictures. It does not use the map.
- Result pictures and tiles come from `/api/jobs/{id}/…`. Their signed links last 12 hours by default. After that, the owner's own session still opens them while the server keeps the result (72 hours by default for guests).

## What you will see

### Layers

```
┌ Layers ───────────────────────────┐
│ RESULTS               [ Compare ] │
│ ☑ Forest loss                 ⋮   │
│   Forest loss · ndvi_2024 · 14:32 │
│   Opacity ───────●──  75 %        │
│   ■ Loss  ■ Gain                  │
│ ☐ Slope classes               ⋮   │
│   Terrain · kohima_dem · 14:10    │
│ ☐ Open water                  ⋮   │
│   Water & floods · s2_june · 13:55│
│                                   │
│ BASE MAP AND OVERLAYS  (as today) │
│ LIVE EARTH             (as today) │
└───────────────────────────────────┘
⋮ = Zoom to · Move up · Move down · Rename · Remove
```

- The list lives in the existing Layers menu, not a new side panel **(my call)**. The map is 380 px high in a tool, so a permanent panel would cover too much of it.
- The top of the list is the top of the map.
- **A new result goes on top and is shown; earlier results stay in the list but are switched off (my call).** Two half-transparent results mix into colours that are in neither legend. You turn on a second one when you want it.
- Every visible layer shows its own legend beside its name. When two or more are visible, a line says: "Overlapping colours mix. Use Compare to read each one."
- Each layer shows its tool, file and time, so two runs of one tool can be told apart.
- Reordering is by menu buttons, which work on phones and with a keyboard. Dragging is left out **(my call)**.
- Removing a layer takes it off the map only. The result itself stays on the server until it expires, and in your account's history if you are signed in.

### Compare

```
┌────────────────────┬────────────────────┐
│ Forest loss 2024   │      Base map only │
│                    ◄►                   │
│                    │                    │
└────────────────────┴────────────────────┘
 Left [Forest loss ▾]  Right [Base map only ▾]  [Swap] [Close]
```

- Compare opens with the top visible layer on the left. The right side is the next result in the list, or "Base map only" if there is just one.
- Each side shows one result, or the base map alone. Your overlays, base map and analysis boundary appear on both sides.
- Both sides pan and zoom together. The slider can be dragged, or moved with the arrow keys.
- Both sides' names stay on the map, and both legends stay in the Layers menu.
- Each side is drawn at the opacity set for that layer.
- While comparing, clicking the map does not open the place card. Starting to draw a boundary closes Compare.
- Compare is vertical-line only **(my call)**.

### Rules

| Situation | What happens |
|---|---|
| The same result is sent again (for example a report updated with accuracy, or contours switched on) | Its layer is updated in place. Your name, order, opacity and on/off choice are kept. |
| Land-cover classes are renamed, which reruns the tool | The new result takes the old layer's place. |
| The tool is run again with other settings or files | A new layer is added. |
| A run fails, a new file is loaded, or another tool opens | Earlier layers stay. The report area clears as today. |
| Results without a position on the map (Carbon, tables, photos without GPS) | No layer. |
| Results made only of shapes (Land survey, photo positions) | A layer without opacity or Compare. Same tool and file name counts as the same result. |
| The server no longer has a result | The layer says "No longer on the server. Run it again." and can be removed. |
| The page is reloaded or the session ended | The list is empty, as the result is today. Keeping it belongs to the projects step. |
| Someone signs in, signs out or changes account | Signing in keeps the list, because guest work moves into the account. Signing out empties it. |

The map moves to a result when it is new, never when a layer is only switched on or updated.

## Approaches to Compare

| | How | For | Against |
|---|---|---|---|
| **A. Second map on top, cut at the slider (recommended)** | A second map, kept in step with the first, shows the right side | The usual way to do this with MapLibre; each side is complete and independent | Uses more memory and graphics while open |
| B. One map, cut inside the drawing step | Tell the graphics card to skip pixels past the slider for each layer | Lightest | Relies on MapLibre's internals, so an update could break it silently |
| C. Two maps side by side | Split the panel in half | Simple | Each map is tiny on a phone, and matching a place across two maps is harder |

I recommend A. The second map exists only while Compare is open and is destroyed on closing, because TerraX has already had to handle browsers taking a map's graphics away. The published `maplibre-gl-compare` add-on was last released in 2021, so I would write the small amount of syncing code rather than depend on it.

For the layers there is one sensible way: keep a list next to today's `output`, and draw one slot per visible layer. `MapController` already does this for overlays.

## For the builder

- **`frontend/src/lib/layers.ts` (new):** the `ResultLayer` type and plain functions to add or update, move, rename, remove and choose the Compare pair. No React, so it can be unit-tested.
  - A layer holds: `key`, `name`, `tool`, `source` (file), `createdAt`, `visible`, `opacity`, `bounds`, `image`, `geojson`.
  - `key` is the job and picture in the image's path, without the signed token. For shapes only, it is tool plus name.
- **`App.tsx`:** receives each tool's output as now and also updates the list. `null` clears `output` only.
- **`ToolOutput`:** gains an optional `replaces` key, used by the land-cover rename.
- **`MapController.ts`:** `resultImage` and `features` take a layer and use slots named by its key. Hidden layers are dropped from the map, so they fetch nothing. Live layers, drawing and the boundary stay above results. Overlays stay below them.
- **`MapPanel.tsx`:** the results list moves to its own component, `ResultLayers.tsx`. Automatic satellite base map and the "Result cells" label follow the top visible result.
- **`MapCompare.tsx` (new):** owns the second map and the slider. It must not take over `window.__terraxMap`, which tests use.
- No server change is needed.

## Tests

- **Unit:** update in place keeps the user's choices; a rerun adds a layer; `replaces` keeps the position; a new token is not a new layer; moving at the ends; the default Compare pair.
- **Browser:**
  - Run Terrain, then Water: both are listed, only Water is shown, and its legend matches.
  - Reorder, fade, hide, rename and remove change the real map layers.
  - Rename a land-cover class: still one layer.
  - Turn on contours: still one layer.
  - Compare: each side shows only its own result; both maps share centre and zoom after a pan; the arrow keys move the slider; closing removes the second map.
  - A deleted result shows the "no longer on the server" message.
  - Phone width: no sideways scroll, and all controls can be reached.
- The existing "map layers panel" test is updated for the new layer names. Every other test must pass unchanged.

## Order of work

Two pull requests, so each can be tested and merged alone:

1. Stacked layers.
2. Compare.

## Known limits

- Older-style pictures without tiles are stretched to their bounding box, so their edges are approximate. The existing note stays and applies per layer. Compare should not be used to judge cell-level alignment on them.
- Comparing two layers shows differences to the eye. It does not measure change; the change tools do that.

## Corrections from planning

Reading the code for the plan changed four details:

1. **Expired results need their own check.** The map library ignores "not found" tiles without raising an error, so an expired layer would just look blank. TerraX asks the server for the layer's picture when a layer is switched on and when the Layers menu opens.
2. **Three more test files name the old map layers** (`upgrades`, `tools`, `residential`). Only the layer lookups in them change; what they check stays the same.
3. **Shapes keep their own switch.** Today you can hide a result's outlines or contours and keep its picture. Each layer keeps that as "Shapes" or "Raster footprint".
4. **A shapes-only result that comes back in a different place moves the map**, because a different file can have the same name.
5. **Shapes with the same name count as the same result only where they overlap.** Every first drawing in Land survey is called "Drawn plot", so the name alone would let a second plot take over the first one's layer. Plots in different places are separate layers. If a later result had switched a plot off, measuring it again shows it on top.

Until Compare is built, the overlap line reads: "Overlapping colours mix. Switch one off to read the other."

## Corrections from planning Compare (2026-12-23)

The map now fills the window with the panels over it, and a trial on the running app settled how the two maps fit together.
Items marked **(my call)** are proposals.

1. **The second map sits inside the first**, just above its drawing surface and below its markers, pop-ups and buttons. It
   takes no input: every drag, click and key goes to the first map, and the second follows. In the trial both agreed to
   the pixel in every frame, at about 1.4 ms per frame.
2. **The slider covers the part of the map that no panel covers**, so opening a panel never hides it.
3. **On a phone, starting Compare closes the Layers sheet and lowers the tool sheet (my call).**
4. **A new result closes Compare and is shown as usual (my call).** An update of a compared result keeps it open.
5. **While comparing, the on/off boxes in the Layers panel are disabled (my call)**, because each side shows exactly one
   result. The two compared results show their side, opacity and legend.
6. **Choosing the result that is already on the other side swaps the two (my call)**, so both sides never show the same.
7. **Each side's name also gives its cell size (my call)**, since the single "Result cells" label cannot serve two results.
8. Results made only of shapes are not drawn while comparing, except the analysis boundary, which is on both sides.
9. If the browser cannot draw a second map, Compare closes and says so.
