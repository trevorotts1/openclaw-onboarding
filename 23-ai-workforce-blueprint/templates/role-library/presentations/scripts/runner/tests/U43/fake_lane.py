from runner.unit_api import Failed, Unit


def write(given):
    if not given.last_reason:
        return Failed("the words were too short")
    return given.save(given.writer.write("You write one slide.", given.last_reason).text)


def join(given):
    return given.save(given.inputs["copy/slide-001"].read_bytes())


def units(run_dir, asked):
    return [Unit("powerpoint/deck", "deck", "local", "delivery/deck.pptx", join, needs=("copy/slide-001",), heavy="powerpoint"),
            Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", write)]
