from fuel import classify_runna_event as c


def test_workout_type_comes_from_description():
    assert c("🏃 Over and Unders 1km • 2.5mi", "Tempo • 2.5mi • 20m - 30m\n\nwarm up") == "hard"
    assert c("🏃 Rolling 800s • 2.5mi", "Intervals • 2.5mi • 25m\n\nwarm up") == "hard"


def test_easy_and_long_unchanged():
    assert c("🏃 2.5mi Easy Run • 2.5mi", "Easy Run • 2.5mi • 25m - 30m\n\nno faster than 10:05/mi") == "easy"
    assert c("🏃 4.5mi Long Run • 4.5mi", "Long Run • 4.5mi • 40m - 50m") == "long"
    assert c("🏃 Over and Unders 1km • 2.5mi") == "easy"


def test_distance_in_miles_and_description_type():
    assert c("🏃 Progression Run • 11mi") == "long"
    assert c("🏃 Fast Finish • 12mi", "Long Run • 12mi • 1h 50m") == "long"
    assert c("🏃 Half Marathon • 13.1mi") == "long"
    assert c("🏃 Long Run with 3 x 10 min @ MP • 12mi") == "long"     # 10 min is a rep
    assert c("🏃 Long run 45 min") == "moderate"


def test_keywords_match_whole_words():
    assert c("🏃 Ons and Offs • 5mi", "Intervals • 5mi") == "hard"
    assert c("🏃 Kick-off Tempo") == "hard"
    assert c("🏃 6 x 800m w/ 90s rest") != "rest"
    assert c("Rest Day") == "rest" and c("🏃 Cross Training") == "rest"
    assert c("🏃 Pre-race Shakeout • 2mi") == "easy"
    assert c("🏃 Easy Run (Race Week)") == "easy"
    assert c("🏃 5km Time Trial • 3.9mi", "Time Trial • 3.9mi") == "hard"
