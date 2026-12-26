# Chronicle

Find a planned day on the Chronicle calendar and open the correct Day view.

## Sub-features

- `chronicle.planned-day` checks the calendar's planned count and the link to the saved day.
- `chronicle.empty-day` checks that a date without activity can still open in Day.
- `chronicle.adjacent-day` checks what dates outside the displayed month announce.

## How to get to it (user POV)

- Select **Chronicle** in the main navigation or open `/history`, then choose **Calendar** if **Trends** is selected. Click a date tile.

## Driving it with Playwright

Preconditions: save a block on `today` using [Day planning](day-planning.md). For the empty path, use a fresh database or a second date with no activity through `today`.

- **Planned date:** open `/history`, select the `Calendar` tab if needed, and look for `getByTestId('chronicle-day-' + today)`. It should show `1 planned` when the fixture has one block. Capture the tile, click it, and expect `/day/<today>` and the saved block on the resulting page.
- **Empty date:** check that the tile's accessible name includes `no Chronicle activity`. Use a date in the displayed month. Click it and verify the URL and day heading match the date.
- **Adjacent date:** record July 31 23:20 to August 1 00:30, open `/history?view=trends&start=2026-07-31&end=2026-08-01` and select the contributing days. In August, the July 31 tile announces the Task Type and `0h 40m`. The July 30 tile announces `Chronicle activity not loaded`, with or without saved activity. Select **Previous month** and check July 31's Actual Block count and August 1's `0h 30m`. Select **Clear** and check that August 1 announces `Chronicle activity not loaded`.
- **Proof:** compare the tile with `GET /api/days/chronicle?month=YYYY-MM` for that date's month. The planned date has the expected `planned_count`. The empty date is absent from that response.

## Gotchas

- The calendar only marks qualifying dates through the application's `today`. A future plan is not a fixture for this path.
