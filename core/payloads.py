"""Builders de payload do agendamento (portados do bot). c = dados da rota:
{missionCode, countryCode, centerCode, visaCategoryCode}."""


def p_application(login_user, c):
    return {
        "countryCode": c["countryCode"], "missionCode": c["missionCode"],
        "loginUser": login_user, "languageCode": "en-US", "visaToken": None,
    }


def p_check_slot(login_user, c):
    return {
        "countryCode": c["countryCode"], "missionCode": c["missionCode"], "vacCode": c["centerCode"],
        "visaCategoryCode": c["visaCategoryCode"], "roleName": "Individual", "loginUser": login_user,
        "payCode": "EMIS" if c["countryCode"] == "ago" else "",
    }


def p_cal(login_user, c, urn, from_date):
    return {
        "countryCode": c["countryCode"], "missionCode": c["missionCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "visaCategoryCode": c["visaCategoryCode"], "fromDate": from_date, "urn": urn,
        "payCode": "EMIS" if c["countryCode"] == "ago" else "",
    }


def p_slot(login_user, c, urn, slot_date):
    return {
        "countryCode": c["countryCode"], "missionCode": c["missionCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "visaCategoryCode": c["visaCategoryCode"], "slotDate": slot_date, "urn": urn,
    }


def p_schedule(login_user, c, urn, allocation_id, amount, currency, is_vac=False):
    pay = "Vac" if is_vac else ("EMIS" if (c["countryCode"] == "ago" or "AOA" in (currency or "")) else "Online")
    return {
        "missionCode": c["missionCode"], "countryCode": c["countryCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "urn": urn, "aurn": None, "notificationType": "none",
        "paymentdetails": {"paymentmode": pay, "RequestRefNo": "", "clientId": "", "merchantId": "",
                           "amount": amount or 0, "currency": currency or "USD"},
        "allocationId": allocation_id, "CanVFSReachoutToApplicant": True, "TnCConsentAndAcceptance": True,
    }


def p_confirm_appt(login_user, c, urn, req_ref, amount, currency):
    return {
        "missionCode": c["missionCode"], "countryCode": c["countryCode"], "loginUser": login_user, "urn": urn,
        "requestReferenceNo": str(req_ref or ""), "amount": amount or 0, "currency": currency or "AOA",
        "cultureCode": "en-US", "centerCode": c["centerCode"], "isCBankPayment": False, "isEMISPayment": True,
    }


def p_upload(login_user, c, file_b64, selfie_b64=""):
    """Upload do passaporte para OCR do servidor. file_b64 = base64 do PNG."""
    return {
        "urn": "", "missionCode": c["missionCode"], "countryCode": c["countryCode"],
        "centerCode": c["centerCode"], "loginUser": login_user, "languageCode": "en-US",
        "visaCategoryCode": c["visaCategoryCode"],
        "fileBytes": file_b64, "selfiImageFileBytes": selfie_b64 or "",
    }


# ── Aplicante (dados do OCR + telefone gerado + email da conta) ──────────────
def um_applicant(cli, login_user, country_code):
    """Monta um aplicante a partir dos dados lidos pelo OCR (cli).
    Portado de umApplicant() do bot. Campos que NÃO vêm do passaporte
    (telefone, email) já vêm preenchidos no dict `cli` pelo fluxo."""
    nat = cli.get("nationalityCode") or (country_code or "").upper()
    return {
        "urn": "", "arn": "", "centerClassCode": None, "selectedSubvisaCategory": None,
        "Subclasscode": None, "dateOfApplication": None, "loginUser": login_user,
        "firstName": cli.get("firstName", ""), "employerFirstName": "", "middleName": None,
        "lastName": cli.get("lastName", ""), "employerLastName": "", "salutation": "",
        "gender": 1 if cli.get("gender") == "Male" else 2,
        "nationalId": None, "VisaToken": None, "employerContactNumber": "",
        "contactNumber": cli.get("phoneNumber", ""), "dialCode": cli.get("phonePrefix", ""),
        "employerDialCode": "",
        "passportNumber": cli.get("passportNumber", ""), "confirmPassportNumber": None,
        "passportExpirtyDate": cli.get("passportExpiry", ""), "dateOfBirth": cli.get("dateOfBirth", ""),
        "emailId": (cli.get("email", "") or "").upper(), "employerEmailId": "",
        "nationalityCode": nat,
        "state": None, "city": None, "isEndorsedChild": False, "applicantType": 0,
        "addressline1": None, "addressline2": None, "pincode": None,
        "referenceNumber": None, "vlnNumber": None, "applicantGroupId": 0,
        "parentPassportNumber": "", "parentPassportExpiry": "",
        "dateOfDeparture": None, "entryType": "", "eoiVisaType": "", "passportType": "",
        "vfsReferenceNumber": "", "familyReunificationCerificateNumber": "",
        "PVRequestRefNumber": "", "PVStatus": "", "PVStatusDescription": "",
        "PVCanAllowRetry": True, "PVisVerified": False, "eefRegistrationNumber": "",
        "isAutoRefresh": True, "helloVerifyNumber": "", "OfflineCClink": "",
        "idenfystatuscheck": False, "vafStatus": None, "SpecialAssistance": "",
        "AdditionalRefNo": None, "juridictionCode": "",
        "canInitiateVAF": False, "canEditVAF": False, "canDeleteVAF": False, "canDownloadVAF": False,
        "Retryleft": "", "visaSubClass": None, "noOfMinorDependents": "0",
        "fathersName": None, "mothersName": None, "dateOfTravel": None,
        "vatNumber": None, "vatCompanyName": None, "vatCompanyAddress": None,
        "ipAddress": cli.get("ipAddress", ""),
        "applicantImage": cli.get("applicantImage", ""),
        "GUID": cli.get("GUID", ""),
    }


def p_applicants(login_user, c, cli_ou_lista):
    lista = cli_ou_lista if isinstance(cli_ou_lista, list) else [cli_ou_lista]
    return {
        "countryCode": c["countryCode"], "missionCode": c["missionCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "visaCategoryCode": c["visaCategoryCode"],
        "isEdit": False, "feeEntryTypeCode": None, "feeExemptionTypeCode": None, "feeExemptionDetailsCode": None,
        "applicantList": [um_applicant(x, login_user, c["countryCode"]) for x in lista],
        "languageCode": c.get("languageCode", "en-US"), "isWaitlist": False,
        "juridictionCode": None, "regionCode": None,
    }


# ── Facial (idnfy) ──────────────────────────────────────────────────────────
def p_idnfy_token(login_user, c, aurn):
    return {
        "missionCode": c["missionCode"], "countryCode": c["countryCode"], "centerCode": c["centerCode"],
        "cultureCode": "en-US", "loginUser": login_user, "aurn": aurn, "scanStatus": "", "languageCode": "en",
    }


def p_idnfy_status(login_user, c, aurn, req_num):
    return {
        "missionCode": c["missionCode"], "countryCode": c["countryCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "aurn": aurn, "requestRefNumber": req_num,
    }


# ── VAS + taxas ─────────────────────────────────────────────────────────────
def p_mapvas(login_user, c, urn):
    return {
        "loginuser": login_user, "missioncode": c["missionCode"], "countrycode": c["countryCode"],
        "urn": urn, "applicants": [],
    }


def p_fees(login_user, c, urn):
    return {
        "missionCode": c["missionCode"], "countryCode": c["countryCode"], "centerCode": c["centerCode"],
        "loginUser": login_user, "urn": urn, "languageCode": "en-US",
    }
