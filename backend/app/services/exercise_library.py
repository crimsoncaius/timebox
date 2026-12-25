from app.schemas.workouts import Exercise

# Original seed. IDs and measurement conventions are immutable.
LIBRARY = {}
for line in """bench|Barbell bench press|Barbell|Chest|total|bench press,flat bench
db-bench|Dumbbell bench press|Dumbbell|Chest|per hand|db bench
incline|Incline barbell bench press|Barbell|Chest|total|incline bench
smith|Smith machine bench press|Smith|Chest|total|smith bench
squat|Barbell back squat|Barbell|Legs|total|squats,back squat
deadlift|Deadlift|Barbell|Back|total|conventional
rdl|Romanian deadlift|Barbell|Legs|total|rdl
row|Barbell row|Barbell|Back|total|bent over row
pulldown|Lat pulldown|Cable|Back|total|pull down
pullup|Pull-up|Bar|Back|bodyweight|chin over bar
weighted|Weighted pull-up|Bar|Back|added|weighted pullup
assisted|Assisted pull-up|Machine|Back|assisted|assisted pullup
press|Dumbbell shoulder press|Dumbbell|Shoulders|per hand|db press
ohp|Overhead press|Barbell|Shoulders|total|ohp
raise|Lateral raise|Dumbbell|Shoulders|per hand|side raise
curl|Dumbbell curl|Dumbbell|Arms|per hand|biceps
extension|Triceps pushdown|Cable|Arms|total|rope extension
legpress|Leg press|Machine|Legs|total|sled
legcurl|Leg curl|Machine|Legs|total|hamstring curl
quad|Leg extension|Machine|Legs|total|quad extension
pushup|Push-up|Floor|Chest|bodyweight|push up
one-arm-row|Single-arm dumbbell row|Dumbbell|Back|unilateral|single arm row,one arm row
seated-row|Seated cable row|Cable|Back|total|low row
cable-fly|Cable fly|Cable|Chest|total|crossover
dips|Dips|Parallel bars|Chest|bodyweight|dip
chin-up|Chin-up|Bar|Back|bodyweight|chinup
hip-thrust|Barbell hip thrust|Barbell|Glutes|total|hip thrust
calf|Standing calf raise|Machine|Legs|total|calf raises
hammer|Hammer curl|Dumbbell|Arms|per hand|neutral grip curl
front-squat|Front squat|Barbell|Legs|total|front squats
incline-dumbbell|Incline dumbbell press|Dumbbell|Chest|per hand|incline db bench
face-pull|Face pull|Cable|Shoulders|total|facepull
split-squat|Single-leg split squat|Barbell|Legs|unilateral|split squat
pec-deck|Pec deck|Machine|Chest|total|machine fly
leg-press-seat|Seated leg press|Machine|Legs|total|horizontal leg press
plank|Plank|Floor|Core|seconds|hold""".splitlines():
    key, name, equipment, muscle, mode, aliases = line.split("|")
    LIBRARY[key] = Exercise(
        name=name, equipment=equipment, muscle=muscle, mode=mode, aliases=aliases.split(",")
    ).model_dump()
