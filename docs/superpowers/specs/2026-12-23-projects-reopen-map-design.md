# Projects that reopen the map

Status: for approval. Decided on 2026-12-23: results the server has deleted stay in a project's list, marked as expired.

## Why

A saved project brings back the boundary, the target, the reports and some preferences, but not the map: every result has
to be found or run again, and its order, opacity and name are lost.

## Goals

1. Saving a project (on the server or as a file) also saves the results on the map: name, tool, file, time, order, on or
   off, opacity, shapes, legend, the pair being compared, and where the map was.
2. Opening it brings all of that back.
3. A result whose picture can no longer be opened stays in the list and says so.

It has failed if a reopened map can mislead: a result shown under the wrong name or legend, or an empty map that looks
like "nothing found" when the picture is only gone.

## Not in this design

- Keeping results longer. The server still deletes them after 72 hours (guests) or 30 days (accounts), by default.
- Giving people you share a project with your pictures. They get names, file names, legends and shapes, not pictures.
- The base map, overlays and live layers: map settings can hold your own map keys.
- Bringing the list back after a page reload without a project; your own files straight on the map; GeoLibre export.

## How it works today (read in the code)

- A project is one JSON document, the same on the server and in the file. Server projects may be 25 MB.
- The server removes the signed part of picture links when it stores a project; a picture then opens only in its owner's
  own session. For "not yours" and "deleted" the server gives the same answer on purpose.
- The app asks whether a picture is gone only for results that are switched on.
- Opening a project joins its reports to yours and replaces boundary, target and preferences.

## Design

**Saving.** The document gets one new optional part, `map`. The format number stays 1, so older projects open here and new
ones open in an older TerraX, which ignores the part. Signed link parts are removed in the browser too, so that a file
never carries access to your pictures.

**Opening.** With results on the map and in the project, TerraX asks: "Replace the 2 results on the map with the 3 in this
project?" Cancel opens nothing. A project without a map leaves the map as it is. You stay on the page you are on; the
message says how many results came back and how many of them have no picture.

**Pictures.** The browser asks once for all results: which of these can I open? The server answers with a fresh signed link
part for each one the asker owns, and nothing for the others. This also marks results that are switched off, and works when
the app and the server are on different addresses.

**Expired results.** The row keeps its name, tool, file, time, legend and shapes, and says:
- a project of your own: "No longer on the server. Run it again." (today's text)
- a shared project or a file: "Its picture is not available: it has expired or belongs to someone else."

Running the tool again adds a new result; the expired one stays until you remove it. Saving the project again keeps it.
If the server cannot be asked, nothing is marked and pictures are tried as usual.

**Files from other people.** A project file is outside input. Only links to TerraX's own results are accepted
(`/api/jobs/<id>/artifacts/…` and `/tiles/…`), and only plain colours in legends, so that a file cannot make the browser
load something from another address. An entry that does not pass is left out; the rest opens.

**Size.** The "too large" message also names map results, since shapes count.

## Approaches

1. **List expired results (chosen).** No storage cost; a deleted picture needs a new run, perhaps a new upload.
2. **Keep a project's results on the server.** Old projects open fully; needs disk space and a limit. Can follow later.
3. **Pictures inside the project.** Independent of the server, but large images do not fit in 25 MB.

## My calls, please check

1. Cancel in the question opens nothing, not even the reports.
2. TerraX does not switch to the map when a project opens.
3. The base map is not saved.
4. People you share a project with see your results' names, file names and shapes.
