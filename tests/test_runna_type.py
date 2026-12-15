from fuel import classify_runna_event as c


def test_workout_type_comes_from_description():
    assert c("🏃 Over and Unders 1km • 2.5mi", "Tempo • 2.5mi • 20m - 30m\n\nwarm up") == "hard"
    assert c("🏃 Rolling 800s • 2.5mi", "Intervals • 2.5mi • 25m\n\nwarm up") == "hard"


def test_easy_and_long_unchanged():
    assert c("🏃 2.5mi Easy Run • 2.5mi", "Easy Run • 2.5mi • 25m - 30m\n\nno faster than 10:05/mi") == "easy"
    assert c("🏃 4.5mi Long Run • 4.5mi", "Long Run • 4.5mi • 40m - 50m") == "long"
    assert c("🏃 Over and Unders 1km • 2.5mi") == "easy"
