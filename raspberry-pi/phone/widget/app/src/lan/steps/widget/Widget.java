package lan.steps.widget;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.SystemClock;
import android.text.format.DateFormat;
import android.view.View;
import android.widget.RemoteViews;

import java.text.NumberFormat;

/**
 * The 5x1 widget. Its numbers come from main-loop.sh (see Update) and are kept in prefs; between two of them the
 * sitting minutes are counted here from the time they arrived. The minute tick is an ELAPSED_REALTIME alarm, which
 * never wakes the phone: while it sleeps the tick waits and runs when the screen comes on, so it costs nothing in Doze.
 */
public class Widget extends AppWidgetProvider {
    static final String TICK = "lan.steps.widget.TICK";
    static final long STALE_MS = 30 * 60 * 1000L;      // older data shows its time in red

    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) { render(c); }

    @Override
    public void onReceive(Context c, Intent i) {
        if (TICK.equals(i.getAction())) render(c);
        else super.onReceive(c, i);
    }

    @Override
    public void onDisabled(Context c) { alarms(c).cancel(tick(c)); }

    static AlarmManager alarms(Context c) { return c.getSystemService(AlarmManager.class); }

    static PendingIntent tick(Context c) {
        Intent i = new Intent(c, Widget.class).setAction(TICK);
        return PendingIntent.getBroadcast(c, 0, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    static void render(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        int[] ids = m.getAppWidgetIds(new ComponentName(c, Widget.class));
        if (ids.length == 0) { alarms(c).cancel(tick(c)); return; }
        SharedPreferences p = c.getSharedPreferences("w", Context.MODE_PRIVATE);
        long now = System.currentTimeMillis(), at = p.getLong("at", 0);
        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);
        Intent open = new Intent(Intent.ACTION_VIEW, Uri.parse("http://steps.lan"));
        v.setOnClickPendingIntent(R.id.root, PendingIntent.getActivity(c, 0, open, PendingIntent.FLAG_IMMUTABLE));

        long sitS = 0;
        if (at == 0) {
            v.setTextViewText(R.id.sit, "–");
            v.setTextViewText(R.id.td, "–");
            v.setTextViewText(R.id.h1, "–");
            v.setTextViewText(R.id.at, "no data yet");
            style(v, "no-data", 0, 0, 0, 0, 0);
        } else {
            String md = p.getString("md", "watching");
            boolean run = p.getInt("run", 1) == 1;
            sitS = p.getInt("sit", 0) + (run ? Math.max(0, (now - at) / 1000) : 0);
            long min = sitS / 60;
            v.setTextViewText(R.id.sit, min < 60 ? min + " min" : String.format("%d h %02d", min / 60, min % 60));
            NumberFormat nf = NumberFormat.getIntegerInstance();
            v.setTextViewText(R.id.td, nf.format(p.getInt("td", 0)));
            v.setTextViewText(R.id.h1, nf.format(p.getInt("h1", 0)));
            v.setTextViewText(R.id.at, "at " + DateFormat.getTimeFormat(c).format(at));
            v.setColor(R.id.at, "setTextColor", now - at > STALE_MS ? R.color.stale : R.color.muted);
            // the bar fills from the last reminder level passed (or 0) to the next one; full past the last
            double prev = 0, next = 0, sm = sitS / 60.0;
            for (String s : p.getString("lv", "50").split(",")) {
                try {
                    double l = Double.parseDouble(s.trim());
                    if (l <= sm) prev = Math.max(prev, l);
                    else if (next == 0 || l < next) next = l;
                } catch (NumberFormatException e) { /* skip */ }
            }
            int pct = next > prev ? (int) Math.round((sm - prev) / (next - prev) * 100) : 100;
            double first = next > 0 && prev == 0 ? next : 0;   // the first level, while none is passed yet
            style(v, md, Math.max(0, Math.min(100, pct)), prev, sm, first, p.getLong("lu", 0) * 1000 - now);
        }
        m.updateAppWidget(ids, v);

        // next tick on the next whole sitting minute (at least 5 s away)
        long ms = 60000 - (sitS * 1000 + (at == 0 ? 0 : (now - at) % 1000)) % 60000;
        alarms(c).set(AlarmManager.ELAPSED_REALTIME, SystemClock.elapsedRealtime() + Math.max(5000, ms), tick(c));
    }

    static final double NEAR_MIN = 10;                 // orange this many minutes before the first reminder level

    /** Colours by mode: walk green; normal (and Light) plain, orange in the last NEAR_MIN minutes before the first
     *  reminder level, red once a level is passed; anything else grey. Light mode after a ride (lightMs > 0 left) shows
     *  a teal "Light 31h" badge in place of "Normal". Light and dark sets in res/values and res/values-night (dark from
     *  steps.lan's own dark palette). */
    static void style(RemoteViews v, String md, int pct, double passed, double sm, double first, long lightMs) {
        int cell, num, bar, chip, chipText;
        String label;
        switch (md) {
            case "walk": label = "Walk"; cell = R.drawable.cell_green; num = R.color.num_green; bar = R.id.bar_green; chip = R.drawable.chip_green; chipText = R.color.chip_green_fg; break;
            case "watching":
                if (lightMs > 0) {
                    long m = lightMs / 60000;
                    label = "Light " + (m >= 60 ? m / 60 + "h" : Math.max(1, m) + "m");
                    chip = R.drawable.chip_teal; chipText = R.color.chip_teal_fg;
                } else { label = "Normal"; chip = R.drawable.chip_grey; chipText = R.color.chip_grey_fg; }
                if (passed > 0) { cell = R.drawable.cell_red; num = R.color.num_red; bar = R.id.bar_red; }
                else if (first > 0 && sm >= first - NEAR_MIN) { cell = R.drawable.cell_orange; num = R.color.num_orange; bar = R.id.bar_orange; }
                else { cell = R.drawable.cell_plain; num = R.color.num_plain; bar = R.id.bar_plain; }
                break;
            default:
                label = md.equals("snoozed") ? "Snoozed" : md.equals("quiet") ? "Quiet" : md.equals("away") ? "Away"
                      : md.equals("paused") ? "Paused" : md.equals("off") ? "Off" : "No data";
                cell = R.drawable.cell_grey; num = R.color.num_grey; bar = R.id.bar_grey; chip = R.drawable.chip_dark; chipText = R.color.chip_dark_fg;
        }
        v.setInt(R.id.cell, "setBackgroundResource", cell);
        v.setColor(R.id.sit, "setTextColor", num);          // colour resources: the launcher resolves them, so dark mode follows
        v.setTextViewText(R.id.chip, "● " + label);
        v.setInt(R.id.chip, "setBackgroundResource", chip);
        v.setColor(R.id.chip, "setTextColor", chipText);
        for (int id : new int[]{R.id.bar_orange, R.id.bar_red, R.id.bar_green, R.id.bar_grey, R.id.bar_plain})
            v.setViewVisibility(id, id == bar ? View.VISIBLE : View.GONE);
        v.setProgressBar(bar, 100, pct, false);
    }
}
