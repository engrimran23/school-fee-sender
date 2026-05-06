# 🔒 LICENSE SECURITY SYSTEM

## How Your Package is Protected

---

## ✅ WHAT'S PROTECTED

### 1. License Key Validation
- Each school gets a unique license key
- License key is generated based on school name
- System validates license key on startup
- If invalid, system shows error and stops

### 2. School-Specific Configuration
- School name stored in .env file
- License key matches school name
- If copied to another school, license won't match

### 3. WhatsApp Session Protection
- Each school uses their own WhatsApp account
- Session saved in school-specific folder
- Package copied to another computer = needs new QR scan

---

## 🎯 HOW IT WORKS

### License Key Format:
```
PTM-XXXX-XXXX-XXXX-XXXX
```

Example:
```
PTM-799C-08F5-DD20-AA8D
```

### How License Key is Generated:
1. School name + current date + secret salt
2. SHA-256 hash created
3. First 16 characters extracted
4. Formatted as PTM-XXXX-XXXX-XXXX-XXXX

### Validation Process:
1. System reads school name from .env
2. System generates expected license key
3. System compares with actual license key
4. If match = system works
5. If no match = error message shown

---

## 🛡️ WHAT HAPPENS IF COPIED?

### Scenario 1: Copy to Another Computer (Same School)
- License key still valid
- WhatsApp session needs to be re-scanned
- System works after QR scan

### Scenario 2: Copy to Another School
- License key doesn't match new school name
- System shows error:
  ```
  ======================================================================
  [ERROR] INVALID LICENSE KEY!
  ======================================================================
  School: OTHER SCHOOL
  License Key: PTM-799C-08F5-DD20-AA8D

  This license key does not match this school name.
  The package may have been copied from another school.
  Please contact support for a valid license.
  ======================================================================
  ```
- System stops working

### Scenario 3: Change School Name in .env
- License key doesn't match new school name
- Same error as above
- System stops working

---

## 📋 LICENSE KEY GENERATION

### For PAK TURK MAARIF - Abdara Road Branch:
```
License Key: PTM-799C-08F5-DD20-AA8D
Expires: 2027-04-26
```

### To Generate New License Key:
1. Open `generate_license.py`
2. Change school name
3. Run: `python generate_license.py`
4. Copy the new license key
5. Update .env file

---

## 🎓 HOW TO USE

### For PAK TURK MAARIF (Current):
Your license key is already configured:
```
SCHOOL_LICENSE_KEY=PTM-799C-08F5-DD20-AA8D
```

### For New Schools:
1. Generate license key using `generate_license.py`
2. Add to .env file:
   ```
   SCHOOL_NAME=New School Name
   SCHOOL_LICENSE_KEY=PTM-XXXX-XXXX-XXXX-XXXX
   ```
3. System will validate on startup

---

## 🔐 SECURITY FEATURES SUMMARY

| Feature | Description | Protection Level |
|---------|-------------|------------------|
| License Key | Unique key per school | High |
| School Name Match | Validates school name | High |
| WhatsApp Session | Each school has own session | Medium |
| PDF Watermark | School name on all PDFs | Medium |
| Database Tracking | Tracks all usage | Medium |

---

## 💡 RECOMMENDATIONS

### For Maximum Security:

1. **Use License Key System** (Already implemented!)
   - Each school gets unique license
   - System validates on startup

2. **Use School's Own WhatsApp**
   - Don't share your WhatsApp session
   - Each school uses their own account

3. **Watermark PDFs** (Already implemented!)
   - School name on all PDFs
   - Easy to trace source if leaked

4. **Track Usage** (Already implemented!)
   - Database tracks all sent messages
   - You can see which school is using

---

## 📞 NEED A NEW LICENSE KEY?

If you need to generate a license key for a new school:

1. Open `generate_license.py`
2. Change the school name
3. Run: `python generate_license.py`
4. Copy the new license key
5. Update the .env file

Or contact me and I'll generate it for you!

---

## ✅ CURRENT STATUS

Your system is protected with:
- ✅ License key validation
- ✅ School name matching
- ✅ WhatsApp session protection
- ✅ PDF watermarks
- ✅ Usage tracking

**Your package is secure!** 🔒

---

**Last Updated:** April 26, 2026
