// Paste each query into InfluxDB's Data Explorer (Script Editor) and save it as a dashboard cell.
// Set the time range to something wide, such as the past 1 year.

// 1. Estimated 1RM per athlete, best set of each day, for one lift.
//    Change "bench-press" to bent-over-row-barbell, pull-ups, easy-grip-bar-biceps-curl or squats. Both people appear as separate lines.
from(bucket: "lifts")
  |> range(start: -1y)
  |> filter(fn: (r) => r._measurement == "lift" and r._field == "e1rm" and r.exercise == "bench-press")
  |> aggregateWindow(every: 1d, fn: max, createEmpty: false)
  |> group(columns: ["who"])

// 2. Weekly training volume (weight x reps) per athlete, all lifts.
from(bucket: "lifts")
  |> range(start: -1y)
  |> filter(fn: (r) => r._measurement == "lift" and r._field == "volume")
  |> group(columns: ["who"])
  |> aggregateWindow(every: 1w, fn: sum, createEmpty: false)

// 3. Heaviest weight lifted per day for one lift.
from(bucket: "lifts")
  |> range(start: -1y)
  |> filter(fn: (r) => r._measurement == "lift" and r._field == "weight" and r.exercise == "squats")
  |> aggregateWindow(every: 1d, fn: max, createEmpty: false)
  |> group(columns: ["who"])

// 4. Bodyweight over time.
from(bucket: "lifts")
  |> range(start: -1y)
  |> filter(fn: (r) => r._measurement == "bodyweight" and r._field == "weight")
  |> group(columns: ["who"])

// 5. Sessions per week per athlete (days with at least one set).
from(bucket: "lifts")
  |> range(start: -1y)
  |> filter(fn: (r) => r._measurement == "lift" and r._field == "set")
  |> aggregateWindow(every: 1d, fn: count, createEmpty: false)
  |> group(columns: ["who"])
  |> aggregateWindow(every: 1w, fn: count, createEmpty: false)
