// When a graphics card clock offset may be applied, kept or undone. No hardware access
// here, so tests/CoolingTests.cs can simulate crashes. Times are in seconds.
using System;
using System.Collections.Generic;

class Tuning
{
    public const double Patience = 10;   // undo a trial after this long without a heartbeat
    public const double MinTest = 50;    // a trial can't be kept before this
    public static readonly int[] CoreRange = { -300, 200 }, MemRange = { -500, 1000 };

    readonly Action<int, int> apply;     // sets core and memory offsets; throws if the card refuses
    public int Core, Mem;                // kept
    public int[] Trial, Saved;           // being tested; last one that passed
    public string Note = "";
    double started, beat;
    bool owed;                           // an undo still has to reach the card

    public Tuning(Action<int, int> apply) { this.apply = apply; }

    public bool Active { get { return Trial != null || Core != 0 || Mem != 0 || owed; } }

    static void Within(int v, int[] range, string what)
    {
        if (v < range[0] || v > range[1])
            throw new Refused(what + " offset must be from " + range[0] + " to " + range[1] + " MHz");
    }

    public void Try(int core, int mem, double now)
    {
        Within(core, CoreRange, "Core"); Within(mem, MemRange, "Memory");
        if (Trial != null) throw new Refused("A test is already running");
        Trial = new[] { core, mem }; started = beat = now; Note = "";
        try { apply(core, mem); }
        catch { Trial = null; Restore(); throw; }
    }

    public void Beat(double now)
    {
        if (Trial == null) throw new Refused(Note == "" ? "No test is running" : Note);
        beat = now;
    }

    public void Keep(double now)
    {
        Beat(now);
        if (now - started < MinTest) throw new Refused("The test hasn't run long enough");
        Core = Trial[0]; Mem = Trial[1]; Saved = Trial; Trial = null;
        Note = "";
    }

    // Ends a trial and goes back to what was kept before it.
    public void Undo(string why) { Trial = null; Note = why; Restore(); }

    public void Stock(string why) { Trial = null; Core = Mem = 0; Note = why; Restore(); }

    void Restore()
    {
        owed = true;
        try { apply(Core, Mem); owed = false; }
        catch (Exception) { }            // the driver may be restarting; Watch tries again
    }

    // Called every second.
    public void Watch(double now, bool driverReset)
    {
        if (driverReset && Active) Stock("The graphics driver reset, so the card is back to stock.");
        else if (Trial != null && now - beat > Patience) Undo("The test stopped responding, so its setting was undone.");
        else if (owed) Restore();
    }

    public Dictionary<string, object> Plain()
    {
        return new Dictionary<string, object> { { "core", Core }, { "mem", Mem }, { "trial", Trial }, { "saved", Saved },
            { "note", Note }, { "core_range", CoreRange }, { "mem_range", MemRange }, { "min_test", MinTest } };
    }
}
