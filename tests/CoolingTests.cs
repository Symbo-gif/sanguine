// Simulates the helper's fan decisions. Run tests\run-cooling-tests.ps1
using System;
using System.Collections.Generic;
using System.Web.Script.Serialization;

static class CoolingTests
{
    static int failed, passed;
    static void Check(string what, bool ok) { if (ok) passed++; else { failed++; Console.WriteLine("FAIL " + what); } }

    static Curve Make(string json) { return Curve.Parse(new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json)); }

    static void Bad(string what, string json)
    {
        try { Make(json); Check(what, false); } catch (Refused) { Check(what, true); }
    }

    static bool Refuses(Action a) { try { a(); return false; } catch (Refused) { return true; } }

    static void Tune()
    {
        int core = 0, mem = 0; bool dead = false;
        var t = new Tuning((c, m) => { if (dead) throw new Refused("gone"); core = c; mem = m; });
        Check("range", Refuses(() => t.Try(500, 0, 0)) && Refuses(() => t.Try(0, 3000, 0)) && core == 0 && !t.Active);
        t.Try(60, 200, 0); Check("applies a trial", core == 60 && mem == 200 && t.Core == 0);
        Check("one test at a time", Refuses(() => t.Try(30, 0, 1)));
        Check("can't keep early", Refuses(() => t.Keep(20)) && t.Core == 0);
        for (int s = 1; s <= 60; s++) { t.Beat(s); t.Watch(s, false); }
        t.Keep(60); Check("kept", t.Core == 60 && core == 60 && t.Saved[1] == 200);
        t.Try(120, 0, 100); t.Watch(105, false); Check("waits", core == 120);
        t.Watch(111, false); Check("silence undoes to the kept setting", core == 60 && mem == 200 && t.Trial == null && t.Note != "");
        Check("late heartbeat is refused", Refuses(() => t.Beat(112)) && Refuses(() => t.Keep(200)));
        t.Try(150, 0, 300); t.Watch(301, true); Check("driver reset means stock", core == 0 && mem == 0 && t.Core == 0 && !t.Active);
        Check("saved is remembered", t.Saved[0] == 60);
        t.Try(60, 0, 400); for (int s = 400; s <= 460; s++) t.Beat(s); t.Keep(460);
        t.Watch(9999, true); Check("a reset while gaming means stock", core == 0 && t.Core == 0);
        t.Try(90, 0, 500); dead = true; t.Watch(520, false); Check("undo is owed while the driver is down", core == 90 && t.Active);
        t.Watch(521, false); dead = false; t.Watch(522, false); Check("and paid when it returns", core == 0 && !t.Active);
        dead = true; Check("refusal leaves no trial", Refuses(() => t.Try(30, 0, 600)) && t.Trial == null);
    }

    static int Main()
    {
        const string good = "{\"source\":\"cpu\",\"points\":[[40,30],[60,50],[80,100]]}";
        Curve c = Make(good);
        Check("below first", c.At(10) == 30); Check("on a point", c.At(60) == 50);
        Check("between", c.At(50) == 40 && c.At(70) == 75); Check("above last", c.At(99) == 100);

        Bad("too slow", "{\"source\":\"cpu\",\"points\":[[40,0],[60,50]]}");
        Bad("falls", "{\"source\":\"cpu\",\"points\":[[40,60],[60,50]]}");
        Bad("same temperature", "{\"source\":\"cpu\",\"points\":[[40,40],[40,50]]}");
        Bad("one point", "{\"source\":\"cpu\",\"points\":[[40,40]]}");
        Bad("too hot a point", "{\"source\":\"cpu\",\"points\":[[40,40],[120,50]]}");
        Bad("text", "{\"source\":\"cpu\",\"points\":\"4050\"}"); Bad("text point", "{\"source\":\"cpu\",\"points\":[\"ab\",\"cd\"]}");
        Bad("source", "{\"source\":\"moon\",\"points\":[[40,30],[60,50]]}"); Bad("empty", "{}");

        Check("hotter", Make(good.Replace("cpu", "hotter")).Read(50, 70) == 70 && Make(good.Replace("cpu", "hotter")).Read(null, 70) == 70);

        var f = new FanPlan { Curve = c }; f.Use(null, true);
        Check("starts on curve", f.Step(50, 40) == 40);
        int? one = f.Step(80, 40); Check("a one-second spike is eased", one > 40 && one <= 48);
        int last = one.Value; bool rising = true;
        for (int i = 0; i < 25; i++) { int v = f.Step(80, 40).Value; rising &= v >= last && v - last <= 9; last = v; }
        Check("reaches the target smoothly", rising && last >= 99);
        for (int i = 0; i < 5; i++) last = f.Step(78, 40).Value;
        Check("ignores a 2 degree dip", last >= 99);
        int before = last; last = f.Step(40, 40).Value; Check("falls gently", before - last <= 3);
        for (int i = 0; i < 80; i++) last = f.Step(40, 40).Value;
        Check("settles low", last <= 34);
        Check("no reading means automatic", f.Step(null, 40) == null);
        f.Use(60, false); Check("manual", f.Step(90, 90) == 60 && f.Mode == "manual");
        f.Use(null, false); Check("auto", f.Step(90, 90) == null && f.Mode == "auto");

        var g = new Guard(); g.Look(60, 60); Check("normal", g.Apply(40) == 40 && g.Apply(null) == null);
        g.Look(95, 60); Check("hot CPU", g.TooHot && g.Apply(40) == 100 && g.Apply(null) == null);
        g.Look(88, 60); Check("stays on until cooler", g.Apply(40) == 100);
        g.Look(84, 60); Check("releases", g.Apply(40) == 40);
        g.Look(60, 87); Check("hot GPU", g.Apply(40) == 100); g.Look(60, 70); Check("GPU releases", g.Apply(40) == 40);
        g.Max = true; Check("max", g.Apply(null) == 100); 
        for (int i = 0; i < 16; i++) g.Look(null, 50); Check("blind hands back", g.Apply(40) == null);
        g.Look(50, 50); Check("sight returns", g.Apply(40) == 100);
        Tune();
        Console.WriteLine(passed + " passed, " + failed + " failed");
        return failed;
    }
}
