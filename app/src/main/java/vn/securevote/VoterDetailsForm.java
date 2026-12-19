package vn.securevote;

import android.graphics.Typeface;
import android.text.InputType;
import android.widget.EditText;
import android.widget.LinearLayout;

import org.json.JSONException;
import org.json.JSONObject;

import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.time.format.ResolverStyle;
import java.util.Locale;

import static vn.securevote.Design.*;

final class VoterDetailsForm {
    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("dd/MM/uuuu", Locale.ROOT)
            .withResolverStyle(ResolverStyle.STRICT);
    private static final ZoneId LOCAL_ZONE = ZoneId.of("Asia/Ho_Chi_Minh");

    private final EditText birthDate;
    private final EditText phone;
    private final EditText affiliation;

    VoterDetailsForm(ScreenActivity screen, LinearLayout into, JSONObject profile) {
        birthDate = screen.privateField(into, "Ngày sinh (không bắt buộc)", "dd/mm/yyyy",
                InputType.TYPE_CLASS_DATETIME | InputType.TYPE_DATETIME_VARIATION_DATE);
        phone = screen.privateField(into, "Điện thoại (không bắt buộc)", "Số liên hệ",
                InputType.TYPE_CLASS_PHONE);
        affiliation = screen.privateField(into, "Đơn vị hoặc khu vực (không bắt buộc)", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        if (profile != null) {
            birthDate.setText(displayDate(value(profile, "birth_date")));
            phone.setText(value(profile, "phone"));
            affiliation.setText(value(profile, "affiliation"));
        }
    }

    JSONObject values() {
        String input = MainActivity.string(birthDate);
        LocalDate date;
        try {
            date = input.isEmpty() ? null : LocalDate.parse(input, DATE);
            if (date != null && date.isAfter(LocalDate.now(LOCAL_ZONE))) {
                birthDate.setError("Ngày sinh phải trước hoặc bằng ngày hiện tại.");
                return null;
            }
        } catch (DateTimeParseException invalid) {
            birthDate.setError("Nhập ngày sinh theo định dạng dd/mm/yyyy.");
            return null;
        }
        try {
            return new JSONObject().put("birth_date", date == null ? JSONObject.NULL : date.toString())
                    .put("phone", optionalValue(phone)).put("affiliation", optionalValue(affiliation));
        } catch (JSONException invalid) {
            throw new IllegalStateException("Invalid voter fields", invalid);
        }
    }

    static void show(ScreenActivity screen, LinearLayout into, JSONObject profile) {
        addDetail(screen, into, "Ngày sinh", displayDate(value(profile, "birth_date")));
        addDetail(screen, into, "Điện thoại", value(profile, "phone"));
        addDetail(screen, into, "Đơn vị hoặc khu vực", value(profile, "affiliation"));
    }

    static String value(JSONObject object, String key) {
        return object.isNull(key) ? "" : object.optString(key);
    }

    private static Object optionalValue(EditText field) {
        String value = MainActivity.string(field);
        return value.isEmpty() ? JSONObject.NULL : value;
    }

    private static String displayDate(String date) {
        if (date.isEmpty()) return "";
        try {
            return DATE.format(LocalDate.parse(date));
        } catch (DateTimeParseException invalid) {
            return "";
        }
    }

    private static void addDetail(ScreenActivity screen, LinearLayout into, String title, String value) {
        if (value.isEmpty()) return;
        screen.space(into, 10);
        into.addView(screen.label(title, 13, MUTED, MEDIUM));
        into.addView(screen.label(value, 16, INK, Typeface.DEFAULT));
    }
}
