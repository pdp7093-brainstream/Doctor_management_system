from django.core.management.base import BaseCommand
from doctor.models import HelpTopic, HelpTopicTranslation
from doctor.help.content.en import TRANSLATIONS as EN_TRANSLATIONS
from doctor.help.content.gu import TRANSLATIONS as GU_TRANSLATIONS
from doctor.help.content.hi import TRANSLATIONS as HI_TRANSLATIONS


TOPICS = [
    {
        'key': 'dashboard',
        'title': 'Dashboard Kaise Use Karein',
        'area': 'daily_work',
        'roles': 'doctor',
        'order': 10,
        'page_url_names': ['doctor:dashboard', 'dashboard'],
        'summary': 'Aaj ke appointments, pending requests aur quick actions ek hi screen par dekhein.',
        'body': (
            '1. Sidebar se **Dashboard** kholein; upar aaj ki date aur summary cards dikhenge.\n'
            '2. Aaj ke patients ki list mein **Continue** button dabakar seedha visit aur prescription khol sakte hain.\n'
            '3. Naya appointment add karne ke liye upar ke quick button ya sidebar se **Appointments** par jaayein.\n'
            '4. Top bar mein bell icon se naye alerts aur **?** icon se is page ki help dekhein.\n\n'
            ':::tip\n'
            'Subah clinic start karte hi pending appointment requests check kar lein.\n'
            ':::\n\n'
            ':::warning\n'
            'Agar doctor leave par hain to pehle **Leaves** mein entry daalein taaki galat slot book na ho.\n'
            ':::'
        ),
    },
    {
        'key': 'appointments',
        'title': 'Appointments',
        'area': 'daily_work',
        'roles': 'all',
        'order': 20,
        'page_url_names': [
            'appointment:manage_appointments',
            'appointment:add_appointment',
            'appointment:appointment_detail',
            'manage_appointments',
            'add_appointment',
            'appointment_detail',
        ],
        'summary': 'Appointments ko dhoondhein, filter karein aur manage karein.',
        'body': (
            '1. Search Patient aur date/status filters se booking dhoondhein.\n'
            '2. Pending request par **Confirm** dabayein; **Reject** se use radd karein.\n'
            '3. **Add Appointment** dabakar patient aur time slot chunein.\n'
            '4. Patient aane par **Continue** dabayein, prescription page khul jayega.\n\n'
            'Related: [Leaves →](/doctor/leaves/)'
        ),
    },
    {
        'key': 'leaves',
        'title': 'Leaves',
        'area': 'daily_work',
        'roles': 'doctor',
        'order': 21,
        'page_url_names': ['doctor:manage_leaves', 'manage_leaves'],
        'summary': 'Leave dates aur session set karein, appointment impact review karein.',
        'body': (
            '1. **From** aur **To** dates chunein, phir **Full Day**, **First Half** ya **Second Half** select karein.\n'
            '2. Reason likhein; affected appointments ka preview check karke **Add Leave** dabayein.\n'
            '3. Leave radd karne ke liye uske saamne **Cancel leave** action use karein.\n\n'
            'Related: [Appointments →](/appointment/manage_appointments/)'
        ),
    },
    {
        'key': 'add_find_patient',
        'title': 'Patient Add, Search aur Family Members',
        'area': 'patients',
        'roles': 'doctor',
        'order': 30,
        'page_url_names': [
            'doctor:add_patient',
            'doctor:manage_patients',
            'doctor:edit_patient',
            'doctor:edit_family',
            'doctor:import_patients',
            'add_patient',
            'manage_patients',
            'edit_patient',
            'edit_family',
            'import_patients',
        ],
        'summary': 'Naya patient register karna, naam/phone/Case No se search karna aur family member jodna.',
        'body': (
            '1. Naya patient banane ke liye **Patients** > **Add Patient** kholein aur naam, phone aur basic details bharein.\n'
            '2. Purana patient dhundhne ke liye **Manage Patients** par jaayein aur search box mein naam, phone ya **Case No.** likhein.\n'
            '3. Details badalne ke liye patient ke row par **Edit** icon dabayein.\n'
            '4. Family member jodne ke liye patient profile kholkar **Family** tab mein **Add family member** par click karein.\n\n'
            ':::tip\n'
            'Ek hi mobile number par poore parivar ke alag-alag Family Members add kiye ja sakte hain.\n'
            ':::\n\n'
            ':::warning\n'
            'Duplicate entry se bachne ke liye naya patient add karne se pehle phone number se ek baar search kar lein.\n'
            ':::'
        ),
    },
    {
        'key': 'patient_details',
        'title': 'Patient Details Page ke Tabs',
        'area': 'patients',
        'roles': 'doctor',
        'order': 40,
        'page_url_names': ['doctor:view_patient', 'view_patient'],
        'summary': 'Overview, Visits, Documents, Family aur Old Data tabs ko samjhein.',
        'body': (
            '1. **Overview** tab mein patient ka address, date of birth, blood group aur latest visit dikhta hai.\n'
            '2. **Visits** tab mein saari purani visits ki list hoti hai; yahin se **Open** ya **Print** par click karein.\n'
            '3. **Documents** tab mein **Doctor uploaded** aur **Patient uploaded** reports ek saath dekhein.\n'
            '4. **Family** tab se parivar ke members dekhein ya naya member add karein.\n'
            '5. **Old Data** tab mein purane paper records ya scan kiye hue files milte hain.\n\n'
            ':::tip\n'
            'Contact number ke paas copy icon par click karke phone number turant copy kar sakte hain.\n'
            ':::'
        ),
    },
    {
        'key': 'old_data',
        'title': 'Old Data Upload',
        'area': 'patients',
        'roles': 'doctor',
        'order': 45,
        'page_url_names': ['doctor:old_data_upload', 'old_data_upload'],
        'summary': 'Purane paper case files aur scan kiye hue reports patient ke record mein upload karein.',
        'body': (
            '1. Sidebar se **Old Data** kholein aur patient search karke select karein.\n'
            '2. **Upload** form mein PDF ya image file chunein aur optional note likhein.\n'
            '3. Save karne ke baad yeh file patient profile ke **Old Data** tab mein dikhegi.\n\n'
            ':::tip\n'
            'Clear photo ya PDF upload karne se purani history padhna aasan rehta hai.\n'
            ':::'
        ),
    },
    {
        'key': 'patient_feedback',
        'title': 'Patient Feedback',
        'area': 'patients',
        'roles': 'doctor',
        'order': 48,
        'page_url_names': ['doctor:feedback_list', 'feedback_list'],
        'summary': 'Patients ke diye hue reviews aur ratings ek jagah dekhein.',
        'body': (
            '1. Sidebar se **Patient Feedback** kholein.\n'
            '2. Har review par patient ka naam, rating aur message padhein.\n'
            '3. Zaroorat ho to **Select All** ya single checkbox se spam feedback delete karein.\n\n'
            ':::tip\n'
            'Achhe reviews se clinic ki service aur patient experience samajhne mein madad milti hai.\n'
            ':::'
        ),
    },
    {
        'key': 'prescription',
        'title': 'Prescription Likhna aur Stock Check',
        'area': 'prescription',
        'roles': 'doctor',
        'order': 50,
        'page_url_names': [
            'appointment:prescription',
            'appointment:start_visit',
            'prescription',
            'start_visit',
        ],
        'summary': 'Case No bharna, Add Medicine, dose chips, Sevan Kaal/Anupana aur stock warning handle karna.',
        'body': (
            '1. Prescription save karne se pehle upar **Case No.** field check karein; naye patient ka Case No zaroori hai.\n'
            '2. Diagnosis aur notes likhne ke baad **Add Medicine** button dabayein.\n'
            '3. Medicine search karke chunein, phir **dose chips** (jaise 1 tab, 2 tsp) par tap karein.\n'
            '4. **Sevan Kaal (When to take)** aur optional **Anupana (take with)** select karein.\n'
            '5. Duration aur quantity check karein; agar stock kam hai aur `"needs N"` warning dikhe to confirm karke aage badhein ya qty adjust karein.\n'
            '6. Ant mein **Save** dabayein; print ke liye **Print** button use karein.\n\n'
            ':::tip\n'
            'Roz use hone wali dose chips aur Sevan Kaal choose karne se typing ka time bahut bachta hai.\n'
            ':::\n\n'
            ':::warning\n'
            'Bina **Case No.** bhare prescription save nahi hoga. Agar `"needs N"` dikhe to dawai ka stock check kar lein.\n'
            ':::'
        ),
    },
    {
        'key': 'create_mix',
        'title': 'Create Mix (Custom Churn / Kadha Mix)',
        'area': 'prescription',
        'roles': 'doctor',
        'order': 60,
        'page_url_names': ['appointment:prescription', 'prescription'],
        'summary': 'Ek se zyada medicines ko milakar custom Ayurvedic mix banana seekhein.',
        'body': (
            '1. Prescription page par **+ Create Mix** button par click karein.\n'
            '2. Mix mein milane wali medicines ek-ek karke search aur select karein.\n'
            '3. Har ingredient ki matra (quantity) aur unit set karein.\n'
            '4. Dose, **Sevan Kaal** aur **Anupana** bharkar **Save** karein.\n\n'
            ':::tip\n'
            'Custom mix mein har dawai ka stock alag se calculate hota hai.\n'
            ':::\n\n'
            ':::warning\n'
            'Mix add karne ke baad main prescription page ko **Save** karna na bhulein.\n'
            ':::'
        ),
    },
    {
        'key': 'continue_previous',
        'title': 'Continue From Previous (Purani Dawai Repeat)',
        'area': 'prescription',
        'roles': 'doctor',
        'order': 70,
        'page_url_names': ['appointment:prescription', 'prescription'],
        'summary': 'Pichhli visit ki dawaiyon ko serial number ke saath nayi visit mein copy karein.',
        'body': (
            '1. Agar patient ki pichhli visit mein medicines thin, to **Continue from previous** button dikhega.\n'
            '2. Button par click karein; modal mein purani medicines unke **No.** (serial number) ke saath dikhengi.\n'
            '3. Jo medicines repeat karni hain unhe tick karein aur add kar dein.\n'
            '4. Nayi list mein unke aage **Continued** badge aur serial number dikhega.\n\n'
            ':::tip\n'
            'Continued medicine ki dose ya days aap add karne ke baad edit bhi kar sakte hain.\n'
            ':::'
        ),
    },
    {
        'key': 'manage_therapies',
        'title': 'Manage Therapies',
        'area': 'therapy',
        'roles': 'doctor',
        'order': 80,
        'page_url_names': [
            'doctor:therapy:therapy_list',
            'doctor:therapy:therapy_edit',
            'therapy_list',
            'therapy_edit',
        ],
        'summary': 'Clinic ki therapies add aur edit karein — naam, duration, sessions, price aur active status.',
        'body': (
            '1. Sidebar se **Therapy** > **Manage Therapies** kholein.\n'
            '2. Nayi therapy banane ya existing ko edit karne par **Name** aur **Duration (min)** bharein.\n'
            '3. **Default sessions** set karein; phir **Per-session price** aur **Package price** daalein.\n'
            '4. **Active** toggle on rakhein taaki therapy prescription mein select ho sake.\n'
            '5. Details check karke **Save** dabayein.\n\n'
            ':::tip\n'
            'Jo therapy filhaal band hai use delete karne ke bajay **Active** off kar dein.\n'
            ':::'
        ),
    },
    {
        'key': 'therapy_sessions',
        'title': 'Therapy Sessions',
        'area': 'therapy',
        'roles': 'all',
        'order': 85,
        'page_url_names': [
            'doctor:therapy:therapy_sessions',
            'doctor:therapy:therapy_session_detail',
            'therapy_sessions',
            'therapy_session_detail',
        ],
        'summary': 'Rozana ke therapy sessions track karein, complete mark karein aur bill banayein.',
        'body': (
            '1. Sidebar se **Therapy** > **Therapy Sessions** kholein.\n'
            '2. Patient ki therapy par click karke **Session Detail** kholein; yahan material aur time dikhta hai.\n'
            '3. Patient ke session karne par session ko done record karein.\n'
            '4. Completed sessions ya poore package ka bill yahin se generate karein.\n\n'
            ':::tip\n'
            'Galti se session mark ho jaaye to **Undo** button se wapas theek kar sakte hain.\n'
            ':::\n\n'
            ':::warning\n'
            'Therapy plan jaldi band karna ho to **Complete early** ya **Reduce plan** option use karein.\n'
            ':::'
        ),
    },
    {
        'key': 'case_file',
        'title': 'Case File Builder aur Printing',
        'area': 'case_file',
        'roles': 'doctor',
        'order': 90,
        'page_url_names': [
            'case_files:list',
            'case_files:builder',
            'case_files:print_page',
            'case_files:print_all',
            'list',
            'builder',
        ],
        'summary': 'Case file pages banana, Auto-arrange, front/back sheet print aur page unlock karna.',
        'body': (
            '1. Sidebar se **Case Files** kholein aur patient select karein.\n'
            '2. Left pane mein visits hain; **Auto-arrange** dabakar visits ko pages par automatically fit karein ya manually chunein.\n'
            '3. Upar page tabs (Sheet Front / Back) dekhein; naye page ke liye **+ New page** par click karein.\n'
            '4. Changes save karne ke liye **Save page** dabayein.\n'
            '5. Print karne ke liye **Print page** (ek page ya **Print new entries** mode) ya **Print all** use karein.\n'
            '6. Agar printed page mein badlav karna ho to **Unlock** button dabakar page kholein.\n\n'
            ':::tip\n'
            'Ek hi paper ke aage-peeche print karne ke liye Sheet ke **Front** aur **Back** tabs ka dhyan rakhein.\n'
            ':::\n\n'
            ':::warning\n'
            'Page **Unlock** tabhi karein jab dobara print nikalna zaroori ho, warna purane paper se alignment mismatch ho sakta hai.\n'
            ':::'
        ),
    },
    {
        'key': 'billing',
        'title': 'Billing, Payment Collection aur Print',
        'area': 'billing',
        'roles': 'all',
        'order': 100,
        'page_url_names': [
            'billing:bill_list',
            'billing:add_bill',
            'billing:bill_detail',
            'billing:print_bill',
            'doctor:billing',
            'bill_list',
            'add_bill',
            'bill_detail',
        ],
        'summary': 'Bill banana, Cash ya UPI se payment collect karna aur paid hone ke baad print nikalna.',
        'body': (
            '1. Sidebar se **Billing** kholein; naye bill ke liye **Add Bill** ya visit ke saamne bill kholein.\n'
            '2. Consultation fee, medicines aur therapy charges check karke bill save karein.\n'
            '3. Payment lene ke liye **Collect Payment** button dabayein.\n'
            '4. **Cash** ya **UPI** select karein (UPI QR Settings mein set hota hai) aur payment confirm karein.\n'
            '5. Bill **Paid** mark hone ke baad **Print** button se receipt print karein.\n\n'
            ':::tip\n'
            'UPI payment lete waqt screen par clinic ka QR code dikhakar patient se turant scan karwa sakte hain.\n'
            ':::\n\n'
            ':::warning\n'
            'Bill print karne se pehle **Collect Payment** zaroor complete karein taaki receipt par Paid status aaye.\n'
            ':::'
        ),
    },
    {
        'key': 'expenses',
        'title': 'Expenses',
        'area': 'billing',
        'roles': 'all',
        'order': 105,
        'page_url_names': [
            'expenses:expense_list',
            'expenses:add_expense',
            'expenses:edit_expense',
            'expenses:expense_detail',
            'expenses:pending_expenses',
            'expenses:category_list',
            'expenses:add_category',
            'expenses:edit_category',
            'expense_list',
            'add_expense',
            'edit_expense',
            'expense_detail',
            'pending_expenses',
            'category_list',
            'add_category',
            'edit_category',
        ],
        'summary': 'Rozana ke kharche add karna, categories manage karna aur pending approval dekhna.',
        'body': (
            '1. Sidebar mein **Expenses** > **Add Expense** par click karein.\n'
            '2. Category chunein, amount likhein aur **Paid via** (Cash/UPI/Bank) select karein.\n'
            '3. Notes ya bill photo attach karke **Save** dabayein.\n'
            '4. **All Expenses** mein purane kharche edit/delete karein aur **Expense Categories** mein nayi category banayein.\n'
            '5. Doctor **Pending Approval** mein jaakar staff ke daale hue kharche approve kar sakte hain.\n\n'
            ':::tip\n'
            'Har kharche ke saath chhota note likhne se mahine ke end mein hisaab milana aasan hota hai.\n'
            ':::'
        ),
    },
    {
        'key': 'medicine_store',
        'title': 'Medicine Store & Restock',
        'area': 'medicine',
        'roles': 'doctor',
        'order': 110,
        'page_url_names': [
            'medicine:manage_medicine',
            'medicine:add_medicine',
            'medicine:edit_medicine',
            'medicine:restock',
            'medicine:medicine_types',
            'medicine:edit_medicine_type',
            'medicine:import_medicine',
            'manage_medicine',
            'add_medicine',
            'edit_medicine',
            'restock',
            'medicine_types',
            'import_medicine',
        ],
        'summary': 'Nayi dawai add karna, medicine types, restock aur Excel se import karna.',
        'body': (
            '1. **Medicine Store** > **Manage Medicine** > **Add Medicine** kholkar dawai ka naam, type aur rate bharein.\n'
            '2. **One pack contains** mein batayein ki 1 pack mein kitni tablets/ml hain.\n'
            '3. Turant stock badhane ke liye medicine ke saamne **Restock** dabayein.\n'
            '4. **Medicine Types** se tablet/syrup/churna types aur **Import Medicine** se bulk Excel upload karein.\n\n'
            ':::tip\n'
            '**One pack contains** sahi bharne se pack kharidne par loose tablets/ml ka stock apne aap calculate ho jaata hai.\n'
            ':::'
        ),
    },
    {
        'key': 'low_stock',
        'title': 'Low Stock Alert',
        'area': 'medicine',
        'roles': 'doctor',
        'order': 115,
        'page_url_names': ['medicine:low_stock', 'low_stock'],
        'summary': 'Kam stock wali dawaiyan dekhein aur khatam hone se pehle restock karein.',
        'body': (
            '1. Sidebar mein **Medicine Store** > **Low Stock Alert** kholein.\n'
            '2. Yahan woh sabhi dawaiyan dikhengi jinka stock alert limit se kam hai.\n'
            '3. Turant stock badhane ke liye **Restock** ya naya bill daalne ke liye **Add Purchase** par jaayein.\n\n'
            ':::warning\n'
            'Sidebar par orange badge **Low Stock Alert** dikhata hai — stock khatam hone se pehle order daal dein.\n'
            ':::'
        ),
    },
    {
        'key': 'vendors',
        'title': 'Vendors (Suppliers)',
        'area': 'medicine',
        'roles': 'doctor',
        'order': 118,
        'page_url_names': [
            'medicine:vendor_list',
            'medicine:add_vendor',
            'medicine:edit_vendor',
            'vendor_list',
            'add_vendor',
            'edit_vendor',
        ],
        'summary': 'Medicine suppliers aur wholesalers ki details add aur update karein.',
        'body': (
            '1. Sidebar se **Medicine Store** > **Vendors** kholein.\n'
            '2. Naye supplier ke liye **Add Vendor** dabayein; naam, phone, address aur GST number bharein.\n'
            '3. Purane supplier ki details badalne ke liye uske naam par **Edit** karein.\n\n'
            ':::tip\n'
            'Vendor save karne ke baad **Purchases** mein bill daalte waqt unhe dropdown se select kar sakte hain.\n'
            ':::'
        ),
    },
    {
        'key': 'purchases',
        'title': 'Purchases (Stock Kharidna)',
        'area': 'medicine',
        'roles': 'doctor',
        'order': 120,
        'page_url_names': [
            'medicine:purchase_list',
            'medicine:add_purchase',
            'medicine:edit_purchase',
            'medicine:purchase_detail',
            'medicine:purchase_medicines',
            'purchase_list',
            'add_purchase',
            'edit_purchase',
            'purchase_detail',
            'purchase_medicines',
        ],
        'summary': 'Supplier ka purchase bill daalna, One pack contains bharna aur stock receive karna.',
        'body': (
            '1. Sidebar se **Medicine Store** > **Purchases** > **Add Purchase** kholein.\n'
            '2. **Vendor** aur invoice date/number chunein.\n'
            '3. Har dawai ke liye packs ki ginti aur **One pack contains** bharein.\n'
            '4. Bill save karke **Receive** mark karein taaki medicine store ka stock badh jaaye.\n\n'
            ':::warning\n'
            'Jab tak purchase ko receive nahi kiya jaata, store ka stock update nahi hota.\n'
            ':::'
        ),
    },
    {
        'key': 'settings',
        'title': 'Clinic, Print Offsets aur Payment Settings',
        'area': 'settings',
        'roles': 'doctor',
        'order': 130,
        'page_url_names': [
            'panel_settings',
            'doctor:settings',
            'clinic:settings',
            'billing:payment_settings',
        ],
        'summary': 'Clinic details, letterhead print margins/offsets aur UPI payment QR set karna.',
        'body': (
            '1. Sidebar se **Settings** kholein; upar 3 tabs dikhenge: **Clinic**, **Print & Letterhead**, aur **Payment**.\n'
            '2. **Clinic** tab mein clinic ka naam, address, phone, logo aur timing update karein.\n'
            '3. **Print & Letterhead** tab mein pre-printed paper ke liye top/left **print offsets** adjust karein.\n'
            '4. **Payment** tab mein clinic ki **UPI ID** aur QR details set karein jo billing par dikhegi.\n'
            '5. Badlav ke baad niche sticky bar par **Save** button dabayein.\n\n'
            ':::tip\n'
            'Print offset badalne ke baad ek blank paper par test print nikal kar letterhead se match kar lein.\n'
            ':::'
        ),
    },
    {
        'key': 'staff',
        'title': 'Staff Management',
        'area': 'settings',
        'roles': 'doctor',
        'order': 132,
        'page_url_names': [
            'doctor:staff',
            'doctor:add_staff',
            'doctor:edit_staff',
            'staff',
            'add_staff',
            'edit_staff',
        ],
        'summary': 'Naya staff (Doctor ya Biller/Front Desk) add karna, role badalna aur password reset karna.',
        'body': (
            '1. Sidebar se **Staff** kholein.\n'
            '2. Naya member jodne ke liye **Add Staff** dabayein, naam, email, phone aur role (**Doctor** ya **Biller**) chunein.\n'
            '3. Details badalne ke liye member par **Edit** aur login password bhejne ke liye **Reset Password** use karein.\n\n'
            ':::warning\n'
            '**Biller** role ko sirf Appointments, Therapy Sessions, Billing aur Expenses dikhte hain — clinical records nahi.\n'
            ':::'
        ),
    },
    {
        'key': 'my_profile',
        'title': 'My Profile',
        'area': 'settings',
        'roles': 'all',
        'order': 135,
        'page_url_names': ['doctor:my_profile', 'my_profile'],
        'summary': 'Apna naam, phone number aur profile photo update karein.',
        'body': (
            '1. Top bar mein apne naam par click karke **My Profile** kholein.\n'
            '2. Apna naam, phone number ya profile photo update karein.\n'
            '3. Changes save karne ke liye **Save** button dabayein.\n\n'
            ':::tip\n'
            'Profile photo upload karne se top bar mein aapki avatar dikhegi.\n'
            ':::'
        ),
    },
    {
        'key': 'reports_archive',
        'title': 'Reports & Archive',
        'area': 'daily_work',
        'roles': 'doctor',
        'order': 138,
        'page_url_names': [
            'reports_archive:export_data',
            'reports_archive:archive_records',
            'reports_archive:archived_appointments',
            'reports_archive:archived_bills',
            'reports_archive:archived_expenses',
            'export_data',
            'archive_records',
            'archived_appointments',
            'archived_bills',
            'archived_expenses',
        ],
        'summary': 'Data Excel/CSV mein export karna, purane records archive karna aur wapas restore karna.',
        'body': (
            '1. Sidebar mein **Reports & Archive** kholein.\n'
            '2. **Export Data** se appointments, bills ya expenses ki report download karein.\n'
            '3. **Archive Records** se purane mahino ka data archive karein taaki rozana ki list saaf rahe.\n'
            '4. **Archived Appointments**, **Archived Bills**, aur **Archived Expenses** mein purana data dekhein ya **Restore** karein.\n\n'
            ':::tip\n'
            'Archive kiya hua data delete nahi hota — zaroorat par kisi bhi waqt restore ho sakta hai.\n'
            ':::'
        ),
    },
    {
        'key': 'notifications',
        'title': 'Notifications Bell aur Inbox',
        'area': 'daily_work',
        'roles': 'all',
        'order': 140,
        'page_url_names': ['notifications:inbox', 'inbox'],
        'summary': 'Naye appointment requests, low stock aur staff alerts dekhna aur clear karna.',
        'body': (
            '1. Top bar mein **Bell icon** par red/orange badge naye alerts dikhata hai.\n'
            '2. Bell par click karke latest notifications padhein; kisi bhi alert par tap karne se woh page khul jaayega.\n'
            '3. Sabhi alerts ek saath read mark karne ke liye **Mark all read** dabayein.\n'
            '4. Purane saare alerts dekhne ke liye **View all** par click karke Notifications Inbox kholein.\n\n'
            ':::tip\n'
            'Zaroori alerts miss na hon isliye din mein 2–3 baar bell icon check karein.\n'
            ':::'
        ),
    },
    {
        'key': 'help_center',
        'title': 'Help Center Kaise Use Karein',
        'area': 'daily_work',
        'roles': 'all',
        'order': 150,
        'page_url_names': ['doctor:help_center', 'doctor:help_article', 'help_center', 'help_article'],
        'summary': 'Search box se guides dhundhna aur kisi bhi page par ? button se turant madad paana.',
        'body': (
            '1. Sidebar mein sabse niche **Help** par click karke Help Center kholein.\n'
            '2. Upar **Search** box mein keyword (jaise `prescription`, `billing`, `case file`) likhkar guide dhundhein.\n'
            '3. Kisi bhi card par click karke poora step-by-step article padhein.\n'
            '4. Kaam karte waqt kisi bhi page par upar **?** button dabakar usi page ki help right drawer mein dekhein.\n\n'
            ':::tip\n'
            'Aapke role (Doctor ya Front Desk / Biller) ke hisaab se sirf kaam ki guides hi yahan dikhti hain.\n'
            ':::'
        ),
    },
]


class Command(BaseCommand):
    help = 'Create or update initial Hinglish HelpTopic entries by key.'

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0
        translation_counts = {'hi': 0, 'gu': 0, 'en': 0}
        translation_created = {'hi': 0, 'gu': 0, 'en': 0}
        translations = {'hi': HI_TRANSLATIONS, 'gu': GU_TRANSLATIONS, 'en': EN_TRANSLATIONS}
        active_keys = [item['key'] for item in TOPICS]
        stale_qs = HelpTopic.objects.exclude(key__in=active_keys)
        stale_count = stale_qs.filter(is_active=True).update(is_active=False)
        for item in TOPICS:
            key = item['key']
            defaults = {k: v for k, v in item.items() if k != 'key'}
            defaults.setdefault('is_active', True)
            topic, created = HelpTopic.objects.update_or_create(key=key, defaults=defaults)
            if created:
                created_count += 1
            else:
                updated_count += 1
            for lang, lang_topics in translations.items():
                translated = lang_topics.get(key)
                if not translated:
                    HelpTopicTranslation.objects.filter(topic=topic, lang=lang).delete()
                    continue
                body = '\n'.join(
                    f'{number}. {step}' for number, step in enumerate(translated['steps'], 1)
                )
                for section, marker in (('tips', 'tip'), ('warnings', 'warning')):
                    for text in translated.get(section, []):
                        body += f'\n\n:::{marker}\n{text}\n:::'
                if translated.get('related'):
                    body += '\n\n' + translated['related']
                _, was_created = HelpTopicTranslation.objects.update_or_create(
                    topic=topic,
                    lang=lang,
                    defaults={
                        'title': translated['title'],
                        'summary': translated['summary'],
                        'body': body,
                    },
                )
                translation_counts[lang] += 1
                if was_created:
                    translation_created[lang] += 1
        self.stdout.write(
            self.style.SUCCESS(
                f'Loaded {len(TOPICS)} help topics ({created_count} created, {updated_count} updated, {stale_count} deactivated).'
            )
        )
        self.stdout.write(
            self.style.SUCCESS(
                'HelpTopicTranslation upserted: '
                f"Hindi {translation_counts['hi']} (new {translation_created['hi']}), "
                f"Gujarati {translation_counts['gu']} (new {translation_created['gu']}), "
                f"English {translation_counts['en']} (new {translation_created['en']})"
            )
        )
