/* Plain-language explanations behind every ⓘ button. Body items are
   paragraphs; an array is a bullet list. */
export const GUIDE = {
  readiness: {
    title: "Readiness",
    body: [
      "A 0–100 score for how ready your body is to train today, built from last night's Garmin data.",
      ["HRV vs your baseline: 35%", "Sleep score: 25%", "Resting heart rate vs your normal: 20%", "Body Battery at wake-up: 20%"],
      "70 and up means Go. 50–69 means Go easy: train, but keep it aerobic. Under 50 means Rest or take a very light day.",
      "If your last 7 days of training load are well above your 4-week average, Go is capped at Go easy, even after a great night.",
    ],
  },
  strain: {
    title: "Strain",
    body: [
      "How hard your last 7 days have been compared with what you're used to. It uses Garmin's training load (EPOC) from every sport, so Burn, Zwift and Peloton count, not just runs.",
      "The ring shows the 7-day load as a share of your usual week (your 4-week average). 100% means a normal week.",
      ["Under 80%: Easing off. There's room to add work.", "80–130%: Steady. This is the sweet spot for building fitness.", "Over 130%: Ramping fast. Injury and illness risk climbs, so hold here or back off."],
    ],
  },
  sleep: {
    title: "Sleep",
    body: [
      "Garmin's sleep score (0–100) from duration, stages, restlessness and stress overnight. 80 and up is good; under 60 is poor.",
      "Under 7 hours most nights slows recovery and blunts training gains, even when the score looks fine.",
      "Deep sleep does most of the physical repair. REM supports learning and mood. Both drop when you sleep short.",
    ],
  },
  hrv: {
    title: "Heart-rate variability",
    body: [
      "The variation in time between heartbeats overnight, in milliseconds. Higher than your own normal usually means you're recovered. Lower means stress, illness, alcohol, a hard session or poor sleep.",
      "HRV is personal, so compare it only with yourself. The shaded band is your Garmin baseline. One low night is noise; several days below the band is a signal to ease off.",
    ],
  },
  rhr: {
    title: "Resting heart rate",
    body: [
      "Your lowest heart rate during sleep. It drifts down as aerobic fitness improves.",
      "A jump of 2 bpm or more above your 30-day average often comes before illness or shows accumulated fatigue.",
    ],
  },
  bodybattery: {
    title: "Body Battery",
    body: [
      "Garmin's 0–100 energy estimate. It charges during sleep and rest and drains with activity and stress.",
      "Waking above about 75 means you recharged well. Peaks that stay under 60 for several days mean you're starting days drained.",
    ],
  },
  vitals: {
    title: "Last night's vitals",
    body: [
      "Each bar shows your normal range: the middle of your last 30 days, give or take one standard deviation. HRV uses Garmin's own baseline. The dot is last night.",
      "Inside the band is normal for you. A dot outside it isn't a problem by itself, but several outside on the same day usually means you need recovery.",
    ],
  },
  coach: {
    title: "Coach brief",
    body: [
      "A short note written each morning from your readiness, last night's recovery, your training load and what's planned today. Claude writes it when an Anthropic API key is set; otherwise Stride uses simple rules.",
      "It's cached for the day and rewritten after a Garmin sync.",
    ],
  },
  week: {
    title: "This week",
    body: [
      "Each day shows its sessions. A filled dot is done, a ring is still planned, and a red ring is missed. Colours are sports: run, Burn, ride, strength and other.",
      "Training time is everything Garmin recorded this week (walking isn't counted). Easy share is time in heart-rate zones 1–2.",
    ],
  },
  weather: {
    title: "Run weather",
    body: [
      "The best one- or two-hour window to run outside in the daylight left today, or tomorrow morning once it's dark. The forecast is Open-Meteo's for where your outdoor Garmin activities usually start (set STRIDE_LAT and STRIDE_LON in .env to change it).",
      "Each hour is scored on feels-like temperature (45–60°F is ideal, and heat counts against it faster than cold), chance of rain, wind and gusts. Freezing rain, storms and snow count heavily. The strip shows the actual temperature.",
      "What to wear follows the feels-like temperature, plus a windproof shell when it's windy, a rain jacket when rain is likely and traction for snow.",
      "Ice, storms, heavy snow or a feels-like of −10°F or colder suggest the treadmill or Zwift instead.",
    ],
  },
  bedtime: {
    title: "Bedtime",
    body: [
      "When to be in bed tonight so you wake at your usual time with the sleep you need. It shows from 3 pm once Garmin has a few nights of sleep times.",
      ["Wake time: the middle of your recent wake-ups on the same weekday, or on weekdays or weekends.", "Sleep need: Garmin's need for tonight, else its baseline, else 8 hours.", "Plus 15 minutes to fall asleep."],
      "It adds 30 minutes before a key, hard or long session tomorrow, or after a short or poor night.",
    ],
  },
  plan: {
    title: "Your plan",
    body: [
      "The winter block template (Burn, Zwift, runs, Peloton strength) merged with Runna runs from your calendar. Tap any day from today on to change it; Stride remembers the change for that date only.",
      ["✓ Done: you did it.", "⇄ Swapped: you did a different sport that counts for it.", "✕ Missed: it was planned and the day has passed.", "Key sessions are the ones that matter most for the block."],
      "Burn focus (upper, lower, core, …) lets Stride arrange the next 7 days so you don't stack legs on legs. Runna runs stay where Runna put them.",
    ],
  },
  load: {
    title: "Training load",
    body: [
      "The solid line is your rolling 7-day Garmin load. The shaded band is the steady zone: 80–130% of your 4-week average, where fitness builds without excessive risk.",
      "Above the band means you're ramping fast. Below it means you're easing off, which is fine for a recovery week.",
    ],
  },
  volume: {
    title: "Weekly minutes",
    body: ["Total training time per week, split by sport, from Garmin. Walking isn't counted. Tap or hover a bar to see the breakdown."],
  },
  intensity: {
    title: "Intensity balance",
    body: [
      "Time in each heart-rate zone across all sports. Most endurance gains come from lots of easy time, so aim for about 80% in zones 1–2.",
      "The common mistake is drifting into zone 3 on easy days: hard enough to tire you, not hard enough to add much. Zones come from your Garmin heart-rate settings.",
    ],
  },
  fitness: {
    title: "Fitness, fatigue and form",
    body: [
      ["Fitness: your 42-day weighted training load. It rises slowly with consistent work.", "Fatigue: your 7-day weighted load. It rises fast after hard weeks.", "Form = fitness − fatigue. Positive means fresh; −10 to −30 is normal while building; below −30 means overreaching."],
      "Before a race, you want fitness high and form slightly positive. That's what a taper does.",
    ],
  },
  mileage: {
    title: "Weekly mileage",
    body: [
      "Miles per week (Monday to Sunday) with your 4-week average as a line. Grow volume gradually: about 10% a week, with an easier week every 3–4.",
      "Tap a bar to see that week's runs.",
    ],
  },
  easypace: {
    title: "Easy pace",
    body: [
      "The median pace of your easy outdoor runs each week. Treadmill runs, workouts, long runs and races are left out, so the trend isn't skewed by what kind of week it was.",
      "If easy pace gets faster at the same effort, your aerobic fitness is improving. Heat, hills and fatigue slow it down, so read the trend over weeks, not single points.",
      "Runna's easy limit: Runna gives easy and long runs a \"no faster than\" pace. Stride saves it while the run is planned (Runna deletes the plan once you finish), then compares your average pace on the day. More than 5 s/mi faster counts as too fast. Workouts, and long runs with faster sections, aren't checked.",
    ],
  },
  predictions: {
    title: "Race predictions",
    body: [
      "What you could run today if you raced all-out, from your last 12 weeks of outdoor runs: whole runs and races from Strava, plus the fastest 1 km, mile and 5 km Garmin found inside each run.",
      "Each effort is scaled to the race distance with Riegel's formula (time × distance ratio^1.06). To stay conservative:",
      ["Efforts under 3 km scale with a steeper 1.08: a fast kilometre says little about lasting a half marathon.", "Older efforts count a little less (0.25% slower per week).", "The prediction comes from your best effort of 3 km or more. Faster short splits pull it at most a third of the way, and not at all after a race or a recent hard run."],
      "High confidence means a race or hard run at a similar distance in the last 6 weeks. Low means a big stretch, such as a marathon from a 5K, or only short splits.",
      "Garmin's VO2 max is a cross-check. Watch estimates usually run fast, so if your runs predict faster than it, confidence drops. Half and marathon times assume you've done the long runs for them.",
    ],
  },
  efficiency: {
    title: "Aerobic efficiency",
    body: ["Speed per heartbeat, averaged over 4-week blocks. Higher means you run faster for the same heart rate, which is the clearest sign aerobic fitness is building."],
  },
  bests: {
    title: "Bests",
    body: [
      "Your fastest average pace on any run at least that long, for the last 90 days and all-time. The time is that pace held over the full distance.",
      "Strava's activity list doesn't include split best-efforts, so these are estimates: a 5K time from a 10K run is conservative.",
    ],
  },
  runtypes: {
    title: "Run types",
    body: [
      "Stride tags every run so you can see the mix. When you set a type in Strava (race, long run, workout), that wins. Otherwise:",
      ["Long: at least 1.75× your typical run, and never under 5 mi.", "Workout: average heart rate at or above 90% of your threshold heart rate.", "Easy: everything else."],
      "Strava's default names (\"Afternoon Run\") are replaced with the type.",
    ],
  },
  streak: {
    title: "Streak",
    body: ["Consecutive weeks with at least one run. The current week only breaks the streak once it's over."],
  },
  heatmap: {
    title: "Year of running",
    body: ["Each square is a day. Darker means more miles: under 3, 3–6, 6–10 and 10 or more."],
  },
  fitnessage: {
    title: "Fitness age",
    body: ["Garmin's estimate of your body's age from VO2 max, resting heart rate, body fat and activity. Achievable is what Garmin thinks you could reach with more vigorous minutes each week."],
  },
  fuel: {
    title: "Fuel targets",
    body: [
      "Daily calories and macros sized to the day's training: rest, easy, moderate/hard or long. It uses completed workouts first, then Runna and the winter plan for days ahead.",
      "Calories start from your resting energy (BMR) and weight, plus the training. Protein stays high every day; carbs move most with training load.",
    ],
  },
  foodlog: {
    title: "Food log",
    body: [
      "Log what you eat and Stride shows it against the day's targets: calories, protein, carbs and fat, and what's left.",
      "Next suggests meals from your own meal plans that fit an even share of what's left for the rest of the day, so you know what, and how much, to eat next. One tap logs a meal; Custom takes anything else.",
      "Foods you log in Lose It show up here too, through Apple Health and Health Auto Export on your phone. Change or delete those in Lose It. Log a food in one place or the other, since both are added up.",
      "Recent foods come first in the Log food sheet, most-used at the top. Servings scale a meal's macros (½ to 2).",
    ],
  },
  sessionfuel: {
    title: "Session fuel",
    body: [
      "Numbers for fuelling each session, from how long it is, how hard it is, the forecast and your own data.",
      ["Carbs during: none under an hour (75 minutes for classes and lifting), 30–60 g per hour up to 2½ hours, and up to 90 g/h beyond that if your gut is trained. Over 60 g/h is capped at 10 g/h above what you've logged in gut training.",
        "Fluid: about 70% of your sweat rate, up to 900 ml an hour. Sodium is added for sessions over 90 minutes or in the heat (~900 mg per litre of sweat).",
        "Before: 1–1.5 g of carbs per kg 2–3 hours ahead of long or hard runs and rides, plus a gel just before. Classes and lifting get a lighter snack with protein.",
        "After: about 0.4 g of protein per kg, and 0.5–1.2 g of carbs per kg depending on how much glycogen the session used."],
      "Indoor sessions (treadmill, Zwift, classes) are treated as warm, because trainers have no breeze.",
    ],
  },
  recovery: {
    title: "Recovery window",
    body: [
      "Shows up for two hours after a Garmin workout of 20 minutes or more. Targets come from the session itself: its burn, how much glycogen it likely used and its intensity.",
      "The first 30 minutes matter most after long or hard sessions, especially with another session within a day. The suggested recovery meals best match the targets; log one and the card turns green.",
    ],
  },
  fuellab: {
    title: "Fuel lab",
    body: [
      "Two quick tests that make session and race fuel yours rather than averages.",
      "Sweat rate: weigh yourself (nude, towelled dry) before and after a 45–60 minute run and note what you drank. Each pound lost is about 450 ml of sweat. Stride uses tests from similar temperatures first.",
      "Gut training: after runs over an hour, log the carbs you took and how your gut felt (1–5). When it felt fine (4–5), the next target goes up 10 g/h, to a ceiling of 90. This is how you get to race-day carb rates without stomach trouble.",
    ],
  },
  racefuel: {
    title: "Race fuel",
    body: [
      "Built from your goal race (Runs → Race) and its predicted finish time.",
      ["Half marathon and longer: carb load the 2 days before (3 for ultras) at 7 g of carbs per kg for a half, 10 for a marathon or longer. Those days show as Carb load in the fuel plan.",
        "Race breakfast: 2 g/kg 3–4 hours before for longer races, 1 g/kg for shorter ones.",
        "During: 30 g/h for 60–90 minute races, 60 g/h up to 2½ hours, more beyond that if your gut training supports it. Gel times come with the mile you'll be at."],
      "Rehearse the exact plan on long runs before race day.",
    ],
  },
  fueltrend: {
    title: "Fuel consistency",
    body: [
      "Logged days from the last 4 weeks against their targets (today isn't counted until it's over). A day is on target with protein at 90% or more and carbs within 80–120%.",
      "Carbs: hard vs easy checks periodisation: big training days should get clearly more carbs than easy and rest days.",
    ],
  },
  weight: {
    title: "Weight",
    body: ["Logging a weight saves it to your history and updates the weight Stride uses for fuel targets. Weigh at the same time of day, ideally on waking, and read the trend rather than single days."],
  },
  zones: {
    title: "Heart-rate zones",
    body: [
      "Your zones as set in Garmin Connect, from max heart rate or threshold.",
      ["Z1 warm-up: very easy.", "Z2 easy: conversational, where most training should be.", "Z3 aerobic: steady and comfortably hard.", "Z4 threshold: hard and sustainable for about an hour.", "Z5 max: short, all-out efforts."],
    ],
  },
  calendar: {
    title: "Calendar",
    body: [
      "A month at a glance, Monday to Sunday. A filled dot is a session you did (from Strava or Garmin), a ring is still planned, and a red ring is a planned session that was missed. Colours are sports.",
      "Tap a day to see its sessions. From today on, you can change a day from there, the same as on the plan.",
    ],
  },
  signals: {
    title: "Heads-up",
    body: [
      "Shows up only when two or more of last night's readings are off your own normal at once: HRV below your baseline, resting heart rate well above your last 30 days, or breathing rate well above it.",
      "One odd reading is usually noise. Several together often follow a hard day, a short night, alcohol, or the start of a cold. If you feel unwell, trust that over any number here.",
    ],
  },
  healthreport: {
    title: "Last 4 weeks",
    body: [
      "Each reading's average over the last 28 days, next to the 28 days before.",
      ["Better or Worse shows only when the change is clearly bigger than your usual night-to-night swings.", "Steady means any difference is small enough to be chance.", "Breathing rate and training are shown without a verdict, because more isn't always better.", "Training counts Strava and Garmin together, without walks."],
    ],
  },
  patterns: {
    title: "Your patterns",
    body: [
      "Stride splits your own nights into two groups, such as after hard days and after rest days, and compares how you recovered. A pattern shows only when both groups have at least 12 nights and the gap clearly stands out.",
      "They describe what has gone together for you so far. Other things can be behind them, and they can change as you get fitter.",
    ],
  },
  goals: {
    title: "Goals",
    body: [
      "Targets that track themselves from Strava and Garmin. There's nothing to log, and each one starts over when its week, month or year does.",
      ["Weeks run Monday to Sunday. The dots are your last 8 weeks, then this one: filled means you hit the target.", "Ahead or behind pace compares you with an even spread across the month or year, up to yesterday.", "Burn & strength counts both. Walks aren't counted.", "Sleep is your average over the last 7 nights."],
      "Your race shows the days since you set it, then the phases still to come. The finish time is what your recent runs point to today, not a forecast for race day.",
    ],
  },
  yearreview: {
    title: "Year in review",
    body: [
      "A calendar year across every sport: Strava, plus Garmin sessions that never reached Strava. A workout in both counts once. Walks aren't counted.",
      ["Fastest pace: your quickest average pace on a run of 5K or longer.", "Best week: Monday to Sunday, by run miles.", "Active days and streaks count any training, not just runs."],
      "This year is compared with the same point last year. Pick a year to look back as far as 2016.",
    ],
  },
  siri: {
    title: "Siri & Shortcuts",
    body: [
      "Ask Siri about today, or add it to a Shortcuts widget. Stride answers in a few short lines: readiness, last night's sleep, today's sessions, tomorrow's key session and today's fuel.",
      ["Open Shortcuts and make a new shortcut.", "Add Get Contents of URL with this address:", `${location.origin}/api/today.txt?key=YOUR_PASSCODE`,
        "Add Speak Text to hear it, or Show Result to read it.", "Name it “Stride today”, then say “Hey Siri, Stride today”."],
      "Replace YOUR_PASSCODE with your Stride passcode. For your own shortcuts, /api/today.json has the same data as JSON.",
    ],
  },
  review: {
    title: "12-week review",
    body: ["Claude reads 12 weeks of your runs, load, recovery and plan, then writes what's working, what isn't and what to change. It costs one API call, so it only runs when you ask."],
  },
};

export const GUIDE_ORDER = [
  ["Today", ["readiness", "strain", "sleep", "coach", "vitals", "week", "weather", "bedtime"]],
  ["Recovery", ["healthreport", "patterns", "signals", "hrv", "rhr", "bodybattery", "fitnessage"]],
  ["Training", ["goals", "plan", "calendar", "load", "volume", "intensity", "fitness", "zones"]],
  ["Running", ["mileage", "easypace", "efficiency", "bests", "predictions", "runtypes", "streak", "heatmap", "yearreview"]],
  ["Fuel", ["fuel", "foodlog", "sessionfuel", "recovery", "racefuel", "fuellab", "fueltrend", "weight"]],
  ["Shortcuts", ["siri"]],
];
