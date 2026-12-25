"use strict";

    

    /* Тут чистая логика разбора тикета, без интерфейса. */

    const PARSER_DICTIONARIES = {
      agents: [
        {
          canonical: "Premier",
          variants: ["Premier", "PREMIER", "premier", "Москва - Premier", "Премьер"]
        },
        {
          canonical: "Lancasta",
          variants: ["Lancasta", "Lankasta", "Ланкаста", "Ланкаста РФ"]
        }
      ],
      caseTypes: {
        p1: [
          "депозит",
          "деп",
          "пополнение",
          "на баланс",
          "баланс",
          "деньги не поступили на счет компании",
          "не поступили на счет компании",
          "не пришли на счет компании",
          "не зачислены компании",
          "нет денег у компании",
          "не поступили компании",
          "п1"
        ],
        p2: [
          "вывод",
          "выигрыш",
          "ww",
          "вв",
          "на карту",
          "карта",
          "деньги не поступили в банк клиенту",
          "не поступили в банк клиенту",
          "не пришли в банк клиенту",
          "клиенту не поступили в банк",
          "нет денег в банке клиента",
          "не поступили клиенту",
          "п2"
        ]
      },
      geo: [
        { canonical: "РФ", variants: ["рф", "россия", "russia", "ru"] },
        { canonical: "КЗ", variants: ["кз", "казахстан", "kazakhstan", "kz"] },
        { canonical: "КГ", variants: ["кг", "киргизия", "кыргызстан", "kg", "kgs"] },
        { canonical: "УЗ", variants: ["уз", "узбекистан", "uz"] }
      ],
      currencies: [
        "руб", "руб.", "рубль", "рубля", "рублей", "р", "р.", "₽", "rub", "rur", "ruble", "rubl", "российский рубль",
        "сом", "сома", "сомов", "кгс", "kgs", "kgs.", "kg", "kyrgyz som", "kyrgyzstani som", "кыргыз сом", "кыргызский сом",
        "сум", "сума", "сумов", "узс", "uzs", "sum", "som", "uzbek som", "ozbek som", "uzbekistani som", "узбекский сум",
        "тенге", "тг", "тг.", "kzt", "kazakh tenge", "казахский тенге",
        "сомони", "тжс", "тдж", "tjs", "somoni", "tajik somoni", "таджикский сомони",
        "манат", "маната", "манатов", "azn", "manat", "azerbaijani manat", "азербайджанский манат",
        "драм", "драма", "драмов", "amd", "dram", "armenian dram", "армянский драм",
        "лари", "gel", "lari", "georgian lari", "грузинский лари",
        "лей", "лея", "леев", "mdl", "leu", "moldovan leu", "молдавский лей",
        "byn", "бел руб", "бел. руб", "белорусский рубль", "belarusian ruble",
        "тмт", "tmt", "turkmen manat", "туркменский манат"
      ]
    };

    const FIELD_LABELS = {
      id: "ID / номер счета",
      dateTime: "Дата время",
      amount: "Сумма",
      caseType: "Тип кейса",
      agent: "Касса",
      code: "Код заявки",
      transaction: "Транзакция",
      referral: "Реферал",
      geo: "Гео"
    };

    const TICKET_REQUIRED_FIELDS = ["id", "dateTime", "amount", "caseType", "agent"];
    const TICKET_INPUT_LABELS = {
      id: "ID",
      dateTime: "дату и время",
      amount: "сумму",
      caseType: "тип кейса",
      agent: "кассу"
    };

    const UNKNOWN = "Неизвестно";

    function getLabeledLineValue(text, labelPattern) {
      const re = new RegExp("^\\s*(?:" + labelPattern + ")\\s*:\\s*([^\\r\\n]+)", "im");
      const match = String(text || "").match(re);
      return match && match[1] ? match[1].trim() : null;
    }

    function cleanStructuredMethodName(value) {
      return String(value || "")
        .replace(/[⭐🌟✨].*$/u, "")
        .replace(/\s+\d[\d\s]*(?:[-–—].*)?$/u, "")
        .replace(/\s+/g, " ")
        .trim();
    }

    function normalizeStructuredParserText(value) {
      return String(value || "")
        .replace(/\\_/g, "_")
        .replace(/\*\*/g, "")
        .replace(/`/g, "")
        .replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/gi, "$1")
        .replace(/\u00a0/g, " ");
    }

    function isMbKassaRucashText(value) {
      return /(^|[^a-zа-я0-9])(?:mb\s*kassa|mbkassa)[\s_-]*rucash(?=$|[^a-zа-я0-9])/i.test(String(value || ""));
    }

    function normalizeU1CaseType(value) {
      const normalized = normalizeText(value).replace(/[\[\]()]/g, " ").replace(/\s+/g, " ").trim();
      if (/^(?:депозит|деп|пополнение|п1)$/.test(normalized)) return "Депозит";
      if (/^(?:вывод|выигрыш|п2)$/.test(normalized)) return "Вывод";
      return null;
    }

    function getU1TicketLines(text) {
      const lines = String(text || "")
        .replace(/\u00a0/g, " ")
        .split(/\r?\n/)
        .map(function(line) { return line.replace(/\s+/g, " ").trim(); })
        .filter(Boolean);
      if (lines.length < 5) return null;
      return lines.slice(0, 5);
    }

    function resolveU1Agent(agentLine) {
      const source = String(agentLine || "").trim();
      if (!source) return { value: null, item: null, source: null };
      if (isMbKassaRucashText(source)) return { value: "Mbkassa Rucash", item: null, source: source };
      const parsedAgent = parseAgent(source);
      const item = findKassaInText(source) || findKassaByNameOrAlias(parsedAgent.value || source);
      return {
        value: item ? getKassaComboText(item) : (parsedAgent.value || source),
        item: item || null,
        source: source
      };
    }

    function parseU1Ticket(text, now) {
      const lines = getU1TicketLines(text);
      if (!lines) return null;
      if (!/^\d{8,14}$/.test(lines[0])) return null;
      if (!/^\d[\d\s]*(?:[,.]\d{1,2})?$/.test(lines[2])) return null;
      const caseType = normalizeU1CaseType(lines[3]);
      if (!caseType || !lines[4]) return null;

      const dateTimeResult = parseDateTime(lines[1], now || new Date());
      if (!dateTimeResult.value || !/\b\d{1,2}:\d{2}(?::\d{2})?\b/.test(dateTimeResult.value)) return null;
      const agentResult = resolveU1Agent(lines[4]);
      return {
        id: lines[0],
        dateTime: dateTimeResult.value,
        amount: normalizeAmountNumber(lines[2]),
        caseType: caseType,
        agent: agentResult.value,
        agentSource: agentResult.source,
        agentItem: agentResult.item,
        code: null,
        transaction: null,
        referral: null,
        geo: parseGeo(lines[4]).value || "РФ",
        sourceType: "u1",
        meta: {
          unknownText: UNKNOWN,
          labels: FIELD_LABELS
        }
      };
    }

    function parseStructuredDepositTicket(text, now) {
      const source = normalizeStructuredParserText(text);
      if (!/\[\s*ДЕПОЗИТ\s*\]|Deposit\s+ID|Сумма\s+пополнения/i.test(source)) return null;

      const account = getLabeledLineValue(source, "Номер\\s+сч[её]та");
      const amountRaw = getLabeledLineValue(source, "Сумма\\s+пополнения");
      const methodRaw = getLabeledLineValue(source, "Метод\\s+оплаты");
      if (!account && !amountRaw && !methodRaw) return null;

      const amount = amountRaw ? normalizeAmountNumber(amountRaw) : null;
      const methodName = cleanStructuredMethodName(methodRaw || "");
      const kassaItem = findKassaInText([methodRaw, methodName].filter(Boolean).join("\n"))
        || findKassaByNameOrAlias(methodName)
        || findKassaByNameOrAlias(methodRaw);
      const parsedAgentResult = parseAgent(methodRaw || methodName || source);
      const agentValue = kassaItem
        ? getKassaComboText(kassaItem)
        : (parsedAgentResult.value || methodName || methodRaw || null);

      return {
        id: account || null,
        dateTime: null,
        amount: amount || null,
        caseType: "Депозит",
        agent: agentValue,
        agentSource: methodRaw || methodName || null,
        agentItem: kassaItem || null,
        code: null,
        transaction: null,
        referral: null,
        geo: parseGeo(source).value || "РФ",
        sourceType: "structuredDeposit",
        meta: {
          unknownText: UNKNOWN,
          labels: FIELD_LABELS
        }
      };
    }

    function getNumberedTicketLineValue(text, labelPattern) {
      const re = new RegExp(
        "^\\s*\\d+\\s*[).]\\s*(?:" + labelPattern + ")\\s*(?:[:#№-]|[–—])?\\s*([^\\r\\n]+)",
        "im"
      );
      const match = String(text || "").match(re);
      return match && match[1] ? match[1].trim() : null;
    }

    function parseNumberedWithdrawalTicket(text, now) {
      const source = normalizeStructuredParserText(text);
      if (!/^\s*\d+\s*[).]\s*ID\s+игрового\s+аккаунта/im.test(source)
          || !/^\s*\d+\s*[).]\s*Сумма\s+вывода/im.test(source)
          || !/^\s*\d+\s*[).]\s*Дата\s+и\s+время\s+совершения\s+вывода/im.test(source)) {
        return null;
      }

      const idRaw = getNumberedTicketLineValue(source, "ID\\s+игрового\\s+аккаунта");
      const amountRaw = getNumberedTicketLineValue(source, "Сумма\\s+вывода");
      const dateTimeRaw = getNumberedTicketLineValue(source, "Дата\\s+и\\s+время\\s+совершения\\s+вывода");
      const transactionRaw = getNumberedTicketLineValue(source, "Номер\\s+заказа\\s*\\(\\s*ID\\s+вывода\\s*\\)");
      const cashboxTitleRaw = getNumberedTicketLineValue(source, "Название\\s+кассы");
      const cashboxIdRaw = getNumberedTicketLineValue(source, "ID\\s+кассы\\s*\\(\\s*EPOS\\s*ID\\s*\\)");

      const idMatch = String(idRaw || "").match(/\b\d{8,15}\b/);
      const transactionMatch = String(transactionRaw || "").match(/\b\d{6,15}\b/);
      const cashboxIdMatch = String(cashboxIdRaw || "").match(/\b\d{4,15}\b/);
      const dateTimeResult = parseDateTime(dateTimeRaw || "", now || new Date());
      const amount = normalizeAmountNumber(amountRaw || "");

      const cashboxId = cashboxIdMatch ? cashboxIdMatch[0] : null;
      const cashboxTitle = String(cashboxTitleRaw || "").trim();
      const cashboxName = stripReserveCityFromCashbox(cashboxTitle) || cashboxTitle || null;
      const kassaItem = (cashboxId ? findKassaByNumber(cashboxId) : null)
        || findKassaInText([cashboxTitle, cashboxName].filter(Boolean).join("\n"))
        || findKassaByNameOrAlias(cashboxName)
        || findKassaByNameOrAlias(cashboxTitle);

      let agentValue = null;
      if (kassaItem) {
        agentValue = getKassaComboText(kassaItem);
      } else if (cashboxId && cashboxName) {
        agentValue = cashboxId + " " + cashboxName;
      } else {
        agentValue = cashboxName || cashboxTitle || cashboxId || null;
      }

      return {
        id: idMatch ? idMatch[0] : null,
        dateTime: dateTimeResult.value,
        amount: amount || null,
        caseType: "Вывод",
        agent: agentValue,
        agentSource: cashboxTitle || cashboxName || cashboxId || null,
        agentItem: kassaItem || null,
        code: null,
        transaction: transactionMatch ? transactionMatch[0] : null,
        referral: null,
        geo: parseGeo(source).value || "РФ",
        sourceType: "numberedWithdrawal",
        meta: {
          unknownText: UNKNOWN,
          labels: FIELD_LABELS
        }
      };
    }

    function parseStructuredWithdrawalTicket(text, now) {
      const source = normalizeStructuredParserText(text);
      if (!/\[\s*ВЫВОД\s*\]|Сумма\s+вывода|Код\s*:/i.test(source)) return null;
      const account = getLabeledLineValue(source, "Номер\\s+сч[её]та");
      const amountRaw = getLabeledLineValue(source, "Сумма\\s+вывода");
      const codeRaw = getLabeledLineValue(source, "Код");
      const methodRaw = getLabeledLineValue(source, "Метод\\s+оплаты");
      if (!account && !amountRaw && !methodRaw && !codeRaw) return null;

      const dateTimeResult = parseDateTime(source, now || new Date());
      const amount = amountRaw ? normalizeAmountNumber(amountRaw) : null;
      const methodName = cleanStructuredMethodName(methodRaw || "");
      const kassaItem = findKassaInText([methodRaw, methodName, source].filter(Boolean).join("\n")) || findKassaByNameOrAlias(methodName) || findKassaByNameOrAlias(methodRaw);
      const parsedAgentResult = parseAgent(methodRaw || methodName || source);
      const agentValue = kassaItem ? getKassaComboText(kassaItem) : (parsedAgentResult.value || methodName || methodRaw || null);
      const codeMatch = String(codeRaw || "").match(/[a-z0-9]{4}/i);

      return {
        id: account || null,
        dateTime: dateTimeResult.value,
        amount: amount || null,
        caseType: "Вывод",
        agent: agentValue,
        code: codeMatch ? codeMatch[0] : null,
        transaction: null,
        referral: null,
        geo: parseGeo(source).value || "РФ",
        sourceType: "structuredWithdrawal",
        meta: {
          unknownText: UNKNOWN,
          labels: FIELD_LABELS
        }
      };
    }

    function parseTicket(rawText, options) {
      const text = String(rawText || "");
      const now = options && options.now ? new Date(options.now) : new Date();
      const u1Ticket = parseU1Ticket(text, now);
      if (u1Ticket) return u1Ticket;
      const structuredDeposit = parseStructuredDepositTicket(text, now);
      if (structuredDeposit) return structuredDeposit;
      const numberedWithdrawal = parseNumberedWithdrawalTicket(text, now);
      if (numberedWithdrawal) return numberedWithdrawal;
      const structuredWithdrawal = parseStructuredWithdrawalTicket(text, now);
      if (structuredWithdrawal) return structuredWithdrawal;
      const reservedRanges = [];

      const dateTimeResult = parseDateTime(text, now);
      collectDateTimeRanges(text, now).forEach(function(range) {
        if (!isOverlapping(range, reservedRanges)) reservedRanges.push(range);
      });
      if (dateTimeResult.range && !isOverlapping(dateTimeResult.range, reservedRanges)) reservedRanges.push(dateTimeResult.range);

      const referralResult = parseReferral(text);
      if (referralResult.range) reservedRanges.push(referralResult.range);

      const idResult = parseId(text, reservedRanges);
      if (idResult.range) reservedRanges.push(idResult.range);

      const transactionResult = parseTransaction(text, reservedRanges);
      if (transactionResult.range) reservedRanges.push(transactionResult.range);

      const confidentAmountResult = parseAmount(text, reservedRanges, 45);
      if (confidentAmountResult.range) reservedRanges.push(confidentAmountResult.range);

      let codeResult = parseCode(text, reservedRanges, 10);
      if (codeResult.range) reservedRanges.push(codeResult.range);

      const amountResult = confidentAmountResult.value
        ? confidentAmountResult
        : parseAmount(text, reservedRanges, 0);
      if (!confidentAmountResult.value && amountResult.range) reservedRanges.push(amountResult.range);

      if (!codeResult.value && !amountResult.value) {
        codeResult = parseCode(text, reservedRanges, 0);
        if (codeResult.range) reservedRanges.push(codeResult.range);
      }

      const parsedAgentResult = parseAgent(text);
      const explicitMbKassaRucash = isMbKassaRucashText(text) || isMbKassaRucashText(parsedAgentResult.value);
      const resolvedKassaItem = explicitMbKassaRucash ? null : (findKassaInText(text) || findKassaByNameOrAlias(parsedAgentResult.value));
      const agentValue = explicitMbKassaRucash
        ? "Mbkassa Rucash"
        : (resolvedKassaItem ? getKassaComboText(resolvedKassaItem) : parsedAgentResult.value);

      return {
        id: idResult.value,
        dateTime: dateTimeResult.value,
        amount: amountResult.value,
        caseType: parseCaseType(text).value,
        agent: agentValue,
        code: codeResult.value,
        transaction: transactionResult.value,
        referral: referralResult.value,
        geo: parseGeo(text).value || "РФ",
        meta: {
          unknownText: UNKNOWN,
          labels: FIELD_LABELS
        }
      };
    }

    function normalizeText(text) {
      return String(text || "")
        .toLowerCase()
        .replace(/ё/g, "е")
        .replace(/[“”"']/g, " ")
        .replace(/\s+/g, " ")
        .trim();
    }

    function escapeRegExp(value) {
      return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    function isOverlapping(range, ranges) {
      if (!range) return false;
      return ranges.some(function(existing) {
        return range.start < existing.end && existing.start < range.end;
      });
    }

    function pad2(value) {
      return String(value).padStart(2, "0");
    }

    function normalizeYear(yearText, now) {
      const currentYear = String((now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date()).getFullYear());
      const source = String(yearText || "").trim();
      if (!source) return currentYear.slice(-2);
      if (source.length === 2) return source;
      return source.slice(-2);
    }

    function normalizeDate(day, month, year, now) {
      return pad2(day) + "." + pad2(month) + "." + normalizeYear(year, now);
    }

    function normalizeDateTime(day, month, year, hour, minute, second, now) {
      const time = pad2(hour) + ":" + pad2(minute) + (second === null || second === undefined || second === "" ? "" : ":" + pad2(second));
      return normalizeDate(day, month, year, now) + " " + time;
    }

    function isValidDateParts(day, month, hour, minute, second, year) {
      if (!(day >= 1 && day <= 31 && month >= 1 && month <= 12 && hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59)) return false;
      if (second !== null && second !== undefined && second !== "" && !(second >= 0 && second <= 59)) return false;
      const fullYear = year ? (String(year).length === 2 ? 2000 + Number(year) : Number(year)) : 2000;
      const date = new Date(fullYear, month - 1, day);
      return date.getFullYear() === fullYear && date.getMonth() === month - 1 && date.getDate() === day;
    }

    function hasAmountLabelBefore(text, start) {
      const prefix = String(text || "").slice(Math.max(0, start - 24), start).toLowerCase();
      return /(?:сумма|amount|итого)\s*[:#-]?\s*$/.test(prefix);
    }

    function buildDateTimeCandidate(match, kind, now) {
      let day;
      let month;
      let year;
      let hour;
      let minute;
      let second;

      if (kind === "dmyDateFirst") {
        day = Number(match[2]); month = Number(match[3]); year = match[4];
        hour = Number(match[5]); minute = Number(match[6]); second = match[7] === undefined ? null : Number(match[7]);
      } else if (kind === "dmyTimeFirst") {
        hour = Number(match[2]); minute = Number(match[3]); second = match[4] === undefined ? null : Number(match[4]);
        day = Number(match[5]); month = Number(match[6]); year = match[7];
      } else if (kind === "ymdDateFirst") {
        year = match[2]; month = Number(match[3]); day = Number(match[4]);
        hour = Number(match[5]); minute = Number(match[6]); second = match[7] === undefined ? null : Number(match[7]);
      } else {
        hour = Number(match[2]); minute = Number(match[3]); second = match[4] === undefined ? null : Number(match[4]);
        year = match[5]; month = Number(match[6]); day = Number(match[7]);
      }

      if (!isValidDateParts(day, month, hour, minute, second, year)) return null;
      const start = match.index + match[0].search(/\d/);
      return {
        value: normalizeDateTime(day, month, year, hour, minute, second, now),
        range: { start: start, end: match.index + match[0].length }
      };
    }

    function findSupportedDateTimeCandidates(text, now) {
      const source = String(text || "");
      const patterns = [
        {
          re: /(^|[^\d])([0-3]?\d)\.(0?[1-9]|1[0-2])(?:\.(\d{2}|\d{4}))?[^\d]{0,24}([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?=$|[^\d])/gi,
          kind: "dmyDateFirst"
        },
        {
          re: /(^|[^\d])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?[^\d]{0,24}([0-3]?\d)\.(0?[1-9]|1[0-2])(?:\.(\d{2}|\d{4}))?(?=$|[^\d.])/gi,
          kind: "dmyTimeFirst"
        },
        {
          re: /(^|[^\d])(\d{4})[.-](0?[1-9]|1[0-2])[.-]([0-3]?\d)[^\d]{0,24}([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?=$|[^\d])/gi,
          kind: "ymdDateFirst"
        },
        {
          re: /(^|[^\d])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?[^\d]{0,24}(\d{4})[.-](0?[1-9]|1[0-2])[.-]([0-3]?\d)(?=$|[^\d])/gi,
          kind: "ymdTimeFirst"
        }
      ];
      const candidates = [];
      patterns.forEach(function(pattern) {
        let match;
        while ((match = pattern.re.exec(source)) !== null) {
          const candidate = buildDateTimeCandidate(match, pattern.kind, now);
          if (candidate) candidates.push(candidate);
        }
      });
      candidates.sort(function(a, b) {
        if (a.range.start !== b.range.start) return a.range.start - b.range.start;
        return (b.range.end - b.range.start) - (a.range.end - a.range.start);
      });
      return candidates;
    }

    function parseDateTime(text, now) {
      const source = String(text || "");
      const current = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date();
      const dateTimeCandidates = findSupportedDateTimeCandidates(source, current);
      if (dateTimeCandidates.length) return dateTimeCandidates[0];

      const ymdRe = /(^|[^\d])(\d{4})[.-](0?[1-9]|1[0-2])[.-]([0-3]?\d)(?=$|[^\d])/g;
      let ymdMatch;
      while ((ymdMatch = ymdRe.exec(source)) !== null) {
        const year = ymdMatch[2];
        const month = Number(ymdMatch[3]);
        const day = Number(ymdMatch[4]);
        if (!isValidDateParts(day, month, 0, 0, null, year)) continue;
        const start = ymdMatch.index + ymdMatch[0].search(/\d/);
        return { value: normalizeDate(day, month, year, current), range: { start: start, end: ymdMatch.index + ymdMatch[0].length } };
      }

      const dmyWithYearRe = /(^|[^\d])([0-3]?\d)\.(0?[1-9]|1[0-2])\.(\d{2}|\d{4})(?=$|[^\d])/g;
      let dmyWithYearMatch;
      while ((dmyWithYearMatch = dmyWithYearRe.exec(source)) !== null) {
        const day = Number(dmyWithYearMatch[2]);
        const month = Number(dmyWithYearMatch[3]);
        const year = dmyWithYearMatch[4];
        if (!isValidDateParts(day, month, 0, 0, null, year)) continue;
        const start = dmyWithYearMatch.index + dmyWithYearMatch[0].search(/\d/);
        return { value: normalizeDate(day, month, year, current), range: { start: start, end: dmyWithYearMatch.index + dmyWithYearMatch[0].length } };
      }

      const dmyWithoutYearRe = /(^|[^\d])([0-3]?\d)\.(0?[1-9]|1[0-2])(?=$|[^\d.])/g;
      let dmyWithoutYearMatch;
      while ((dmyWithoutYearMatch = dmyWithoutYearRe.exec(source)) !== null) {
        const day = Number(dmyWithoutYearMatch[2]);
        const month = Number(dmyWithoutYearMatch[3]);
        const start = dmyWithoutYearMatch.index + dmyWithoutYearMatch[0].search(/\d/);
        if (hasAmountLabelBefore(source, start)) continue;
        if (!isValidDateParts(day, month, 0, 0, null, current.getFullYear())) continue;
        return { value: normalizeDate(day, month, null, current), range: { start: start, end: dmyWithoutYearMatch.index + dmyWithoutYearMatch[0].length } };
      }

      return { value: null, range: null };
    }

    function collectDateTimeRanges(text, now) {
      const source = String(text || "");
      const current = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date();
      const ranges = [];
      const addRange = function(range) {
        if (range && !isOverlapping(range, ranges)) ranges.push(range);
      };

      findSupportedDateTimeCandidates(source, current).forEach(function(candidate) { addRange(candidate.range); });

      const dateOnlyPatterns = [
        { re: /(^|[^\d])(\d{4})[.-](0?[1-9]|1[0-2])[.-]([0-3]?\d)(?=$|[^\d])/g, kind: "ymd" },
        { re: /(^|[^\d])([0-3]?\d)\.(0?[1-9]|1[0-2])\.(\d{2}|\d{4})(?=$|[^\d])/g, kind: "dmyYear" },
        { re: /(^|[^\d])([0-3]?\d)\.(0?[1-9]|1[0-2])(?=$|[^\d.])/g, kind: "dmy" }
      ];

      dateOnlyPatterns.forEach(function(pattern) {
        let match;
        while ((match = pattern.re.exec(source)) !== null) {
          let day; let month; let year;
          if (pattern.kind === "ymd") { year = match[2]; month = Number(match[3]); day = Number(match[4]); }
          else { day = Number(match[2]); month = Number(match[3]); year = pattern.kind === "dmyYear" ? match[4] : current.getFullYear(); }
          const start = match.index + match[0].search(/\d/);
          const range = { start: start, end: match.index + match[0].length };
          if (pattern.kind === "dmy" && hasAmountLabelBefore(source, start)) continue;
          if (isOverlapping(range, ranges)) continue;
          if (isValidDateParts(day, month, 0, 0, null, year)) addRange(range);
        }
      });

      return ranges;
    }

    function getTextLineRange(text, index) {
      const value = String(text || "");
      const start = value.lastIndexOf("\n", Math.max(0, index - 1)) + 1;
      const nextBreak = value.indexOf("\n", index);
      const end = nextBreak === -1 ? value.length : nextBreak;
      return { start: start, end: end, text: value.slice(start, end) };
    }

    function isKassaNumberContextLine(line) {
      return /(?:epos\s*id|epos|номер\s+кассы|касса\s*№?|cashbox\s*id)/i.test(String(line || ""));
    }

    function isTransactionNumberByNewRule(value) {
      const digits = String(value || "").replace(/\D/g, "");
      return digits.length === 11 && /^[45]/.test(digits);
    }

    function isIdNumberByNewRule(value) {
      const digits = String(value || "").replace(/\D/g, "");
      if (!(digits.length > 8 && digits.length < 16)) return false;
      if (isTransactionNumberByNewRule(digits)) return false;
      return true;
    }

    function parseId(text, reservedRanges) {
      const numberRe = /\b\d{9,15}\b/g;
      let match;
      while ((match = numberRe.exec(text)) !== null) {
        const value = match[0];
        const range = { start: match.index, end: match.index + value.length };
        if (isOverlapping(range, reservedRanges)) continue;

        const line = getTextLineRange(text, match.index).text;
        if (isKassaNumberContextLine(line)) continue;
        if (isIdNumberByNewRule(value)) {
          return { value: value, range: range };
        }
      }

      return { value: null, range: null };
    }

    function parseTransaction(text, reservedRanges) {
      const transactionRe = /\b[45]\d{10}\b/g;
      let match;
      while ((match = transactionRe.exec(text)) !== null) {
        const range = { start: match.index, end: match.index + match[0].length };
        if (!isOverlapping(range, reservedRanges)) {
          return { value: match[0], range: range };
        }
      }
      return { value: null, range: null };
    }

    function parseCode(text, reservedRanges, minScore) {
      const minimumScore = typeof minScore === "number" ? minScore : 0;
      const candidates = [];
      const labeledRe = /(^|[^a-zа-я0-9])(?:код|заявк[аи]|code|ticket)\s*[:#№-]?\s*([a-z0-9]{4})(?=$|[^a-zа-я0-9])/gi;
      const generalRe = /\b[a-z0-9]{4}\b/gi;
      let match;

      while ((match = labeledRe.exec(text)) !== null) {
        const codeValue = match[2];
        const codeStart = match.index + match[0].lastIndexOf(codeValue);
        const range = { start: codeStart, end: codeStart + codeValue.length };
        if (!isOverlapping(range, reservedRanges)) {
          if (50 >= minimumScore) {
            candidates.push({ value: codeValue.toLowerCase(), range: range, score: 50 });
          }
        }
      }

      while ((match = generalRe.exec(text)) !== null) {
        const value = match[0];
        const range = { start: match.index, end: match.index + value.length };
        if (isOverlapping(range, reservedRanges)) continue;

        const hasLatin = /[a-z]/i.test(value);
        const hasDigit = /\d/.test(value);
        const score = hasLatin && hasDigit ? 30 : hasLatin ? 20 : 2;
        if (score >= minimumScore) {
          candidates.push({ value: value.toLowerCase(), range: range, score: score });
        }
      }

      candidates.sort(function(a, b) {
        return b.score - a.score || a.range.start - b.range.start;
      });

      return candidates[0] || { value: null, range: null };
    }

    function normalizeAmountNumber(numberText) {
      const source = String(numberText || "").replace(/\u00a0/g, " ").trim();
      if (!source) return "";
      const match = source.match(/\d[\d\s.,]*/);
      if (!match) return "";

      let compact = match[0].trim().replace(/\s+/g, "");
      if (!/^[\d.,]+$/.test(compact)) return "";

      const separators = compact.match(/[.,]/g) || [];
      if (!separators.length) return compact.replace(/\D/g, "");

      const lastDot = compact.lastIndexOf(".");
      const lastComma = compact.lastIndexOf(",");
      const lastSeparatorIndex = Math.max(lastDot, lastComma);
      const fraction = compact.slice(lastSeparatorIndex + 1);

      // Последние 1–2 цифры после разделителя считаются копейками/дробной частью.
      if (/^\d{1,2}$/.test(fraction)) {
        return compact.slice(0, lastSeparatorIndex).replace(/\D/g, "");
      }

      // Группы по три цифры считаются разделителями тысяч:
      // 12.000, 1.200.000, 12,000, 1,200,000.
      const grouped = compact.split(/[.,]/);
      if (grouped.length > 1 && grouped.slice(1).every(function(part) { return /^\d{3}$/.test(part); })) {
        return grouped.join("");
      }

      return compact.replace(/\D/g, "");
    }

    function amountCandidate(value, range, score) {
      const source = String(value || "").trim();
      if (/\)\s*$/.test(source)) return null;
      if (!/^[\d\s.,]+$/.test(source)) return null;
      const normalized = normalizeAmountNumber(source);
      if (!normalized) return null;
      return { value: String(Number(normalized)), range: range, score: score };
    }

    function isAmountDateFragment(text, rawValue, range) {
      const previous = text[range.start - 1] || "";
      const next = text[range.end] || "";
      const touchesDateOrTimeSeparator = /[.:]/.test(previous) || /[.:]/.test(next);
      const decimalContinues = /[,.]/.test(next) && /[,.]/.test(String(rawValue));
      return touchesDateOrTimeSeparator || decimalContinues;
    }

    function isNumberedListMarker(text, range) {
      const line = getTextLineRange(text, range.start);
      const relativeStart = range.start - line.start;
      const before = line.text.slice(0, relativeStart);
      const after = line.text.slice(relativeStart + (range.end - range.start));
      return /^\s*$/.test(before) && /^\s*[).](?:\s+|$)/.test(after);
    }

    function parseAmount(text, reservedRanges, minScore) {
      const minimumScore = typeof minScore === "number" ? minScore : 0;
      const candidates = [];
      const numberPattern = "\\d{1,3}(?:(?:\\s|[.,])\\d{3})+|\\d+";
      const moneyNumberPattern = "(" + numberPattern + ")(?:[,.]\\d{1,2})?";
      const currencyWords = PARSER_DICTIONARIES.currencies.slice().sort(function(a, b) {
        return b.length - a.length;
      }).map(escapeRegExp).join("|");
      const currencyBoundary = "(?=$|[^a-zа-я0-9])";
      const patterns = [
        { re: new RegExp("\\b(?:сумма|amount|итого)\\s*[:#-]?\\s*(" + moneyNumberPattern + ")", "gi"), score: 60, group: 1 },
        { re: new RegExp("(^|[^\\d:.])(" + moneyNumberPattern + ")\\s*(?:" + currencyWords + ")" + currencyBoundary, "gi"), score: 55, group: 2 },
        { re: new RegExp("\\b(" + moneyNumberPattern + ")\\b", "g"), score: 20, group: 1 },
        { re: /\b(\d{1,3}(?:\s\d{3})+)\b/g, score: 45, group: 1 }
      ];

      patterns.forEach(function(pattern) {
        let match;
        while ((match = pattern.re.exec(text)) !== null) {
          const rawValue = match[pattern.group];
          const start = match.index + match[0].indexOf(rawValue);
          const range = { start: start, end: start + rawValue.length };
          if (isOverlapping(range, reservedRanges)
              || isAmountDateFragment(text, rawValue, range)
              || isNumberedListMarker(text, range)) continue;

          const candidate = amountCandidate(rawValue, range, pattern.score);
          if (candidate && candidate.score >= minimumScore) candidates.push(candidate);
        }
      });

      candidates.sort(function(a, b) {
        return b.score - a.score || a.range.start - b.range.start;
      });

      return candidates[0] || { value: null, range: null };
    }

    function parseCaseType(text) {
      const normalized = normalizeText(text);
      const p1Score = scoreDictionary(normalized, PARSER_DICTIONARIES.caseTypes.p1);
      const p2Score = scoreDictionary(normalized, PARSER_DICTIONARIES.caseTypes.p2);

      if (p1Score === 0 && p2Score === 0) return { value: null };
      if (p2Score > p1Score) return { value: "Вывод" };
      return { value: "Депозит" };
    }

    function scoreDictionary(normalizedText, phrases) {
      return phrases.reduce(function(score, phrase) {
        const normalizedPhrase = normalizeText(phrase);
        if (!normalizedPhrase) return score;
        return normalizedText.includes(normalizedPhrase) ? score + normalizedPhrase.length : score;
      }, 0);
    }

    function parseAgent(text) {
      const normalized = normalizeText(text);
      const specialAgent = parseSpecialAgent(text);
      if (specialAgent.value) {
        return specialAgent;
      }
      for (let i = 0; i < PARSER_DICTIONARIES.agents.length; i += 1) {
        const agent = PARSER_DICTIONARIES.agents[i];
        for (let j = 0; j < agent.variants.length; j += 1) {
          if (normalized.includes(normalizeText(agent.variants[j]))) {
            return { value: agent.canonical };
          }
        }
      }

      const listedAgent = parseListedAgent(text, RC_AGENTS);
      if (listedAgent.value) {
        return listedAgent;
      }

      const cashPayAgent = parseCashPayAgent(text);
      if (cashPayAgent.value) {
        return cashPayAgent;
      }

      const latinWordRe = /\b[a-z]{7,}\b/gi;
      let match;
      while ((match = latinWordRe.exec(text)) !== null) {
        const word = match[0];
        if (!isCommonLatinToken(word)) {
          return { value: word };
        }
      }

      return { value: null };
    }

    function parseSpecialAgent(text) {
      const source = String(text || "");
      if (isMbKassaRucashText(source)) {
        return { value: "Mbkassa Rucash" };
      }
      const mbKassaKgRe = /(^|[^a-zа-я0-9])(?:mbkassa\s*kg|mb\s+kassa\s+kg|mb\s+kassakg)(?=$|[^a-zа-я0-9])/i;
      if (mbKassaKgRe.test(source)) {
        return { value: "MBKASSA KG" };
      }

      const oneMoreDepRe = /(^|[^a-zа-я0-9])(?:one\s*more\s*dep\.?\s*kg|one\s*more\s*dep\.?|onemoredep\s*kg|onemoredep|omd)(?=$|[^a-zа-я0-9])/i;
      if (oneMoreDepRe.test(source)) {
        return { value: "OneMoreDep" };
      }

      return { value: null };
    }

    function parseListedAgent(text, agents) {
      const normalized = normalizeText(text).replace(/\s+/g, "");
      const sortedAgents = agents.slice().sort(function(a, b) {
        return normalizeText(b).length - normalizeText(a).length;
      });

      for (let i = 0; i < sortedAgents.length; i += 1) {
        const agent = sortedAgents[i];
        const normalizedAgent = normalizeText(agent).replace(/\s+/g, "");
        if (normalizedAgent && normalized.includes(normalizedAgent)) {
          return { value: agent };
        }
      }

      return { value: null };
    }

    function parseCashPayAgent(text) {
      const latinWordRe = /\b[a-z]+\b/gi;
      const words = [];
      let match;

      while ((match = latinWordRe.exec(text)) !== null) {
        words.push(match[0]);
      }

      for (let i = 0; i < words.length; i += 1) {
        const word = words[i];
        const lower = word.toLowerCase();
        const isStandalone = lower === "cash" || lower === "pay";
        const hasCashPayInside = !isStandalone && (lower.includes("cash") || lower.includes("pay"));

        if (hasCashPayInside) {
          return { value: word };
        }

        if (isStandalone) {
          const previous = words[i - 1];
          if (previous && !isCommonLatinToken(previous)) {
            return { value: previous + " " + word };
          }
          return { value: word };
        }
      }

      return { value: null };
    }

    function isCommonLatinToken(word) {
      return ["amount", "ticket", "russia", "kazakhstan", "mbkassa"].includes(String(word).toLowerCase());
    }

    function parseReferral(text) {
      const referralRe = /(^|[^a-zа-я0-9])(?:реферал|реф|ref)\s*[:#№-]?\s*(\d{1,4})(?=$|[^a-zа-я0-9])/gi;
      const match = referralRe.exec(text);
      if (!match) return { value: null, range: null };

      return {
        value: "Реферал " + match[2],
        range: { start: match.index, end: match.index + match[0].length }
      };
    }

    function parseGeo(text) {
      const normalized = normalizeText(text);
      for (let i = 0; i < PARSER_DICTIONARIES.geo.length; i += 1) {
        const item = PARSER_DICTIONARIES.geo[i];
        for (let j = 0; j < item.variants.length; j += 1) {
          const variant = normalizeText(item.variants[j]);
          const variantRe = new RegExp("(^|[^a-zа-я0-9])" + escapeRegExp(variant) + "([^a-zа-я0-9]|$)", "i");
          if (variantRe.test(normalized)) {
            return { value: item.canonical };
          }
        }
      }
      return { value: "РФ" };
    }

    /* Тут собирается готовый текст тикета. */

    function getTicketMissingField(parsed) {
      const requiredFields = parsed && (parsed.sourceType === "structuredWithdrawal" || parsed.sourceType === "structuredDeposit")
        ? ["id", "amount", "caseType", "agent"]
        : TICKET_REQUIRED_FIELDS;
      for (let i = 0; i < requiredFields.length; i += 1) {
        const key = requiredFields[i];
        if (!parsed || !parsed[key]) return key;
      }
      return null;
    }

    function getTicketMissingPrompt(parsed) {
      const missingKey = getTicketMissingField(parsed);
      return missingKey ? "Введите " + (TICKET_INPUT_LABELS[missingKey] || FIELD_LABELS[missingKey] || missingKey) : null;
    }

    function withFallback(value, label) {
      return value ? value : label + ": " + UNKNOWN;
    }

    function compactFallback(value) {
      return value ? value : "-------";
    }


    function normalizeLogDigits(value) {
      return String(value || "").replace(/\D/g, "");
    }

    function looksLikeAmountLog(raw, line) {
      const source = String(raw || "").trim();
      if (!source || /\)\s*$/.test(source) || !/^[\d\s.,]+$/.test(source)) return false;
      const prefix = String(line || "").slice(0, Math.max(0, String(line || "").indexOf(raw))).toLowerCase();
      return /(?:сумма|amount|итого|пополнения|вывода)\s*[:#-]?\s*$/.test(prefix) || /(?:₽|руб|rub|uzs|tjs|kgs|сом|сум)/i.test(String(line || ""));
    }

    function describeLogNumber(raw, line) {
      const digits = normalizeLogDigits(raw);
      if (!digits) return "Число найдено, но после очистки не осталось цифрового значения.";
      if (isKassaNumberContextLine(line)) {
        const kassa = findKassaByNumber(digits);
        return kassa
          ? digits + " считается номером кассы, потому что находится в строке с Epos ID / Номер кассы. Найдено совпадение: " + getKassaComboText(kassa) + "."
          : digits + " считается номером кассы по контексту строки Epos ID / Номер кассы, даже если такой номер не найден во встроенной базе.";
      }
      const kassaByNumber = findKassaByNumber(digits);
      if (kassaByNumber) {
        return digits + " считается номером кассы, потому что совпадает с номером во встроенной базе: " + getKassaComboText(kassaByNumber) + ".";
      }
      if (isTransactionNumberByNewRule(digits)) {
        return digits + " считается транзакцией: длина 11 символов и число начинается с 4 или 5.";
      }
      if (isIdNumberByNewRule(digits)) {
        return digits + " считается ID игрока: длина больше 8 и меньше 16 символов; исключение для 11-значных транзакций на 4/5 не сработало.";
      }
      if (looksLikeAmountLog(raw, line)) {
        return raw.trim() + " считается суммой: рядом есть метка суммы или валюта; в значении допустимы только цифры, пробелы, точка и запятая.";
      }
      return digits + " найдено как число, но не выбрано как ID: длина не попадает в диапазон 9–15 или сработал другой приоритет.";
    }

    function describeLogKassaName(item, raw, line) {
      const numbers = String(line || "").match(/\b\d{4,}\b/g) || [];
      const mismatch = numbers.map(findKassaByNumber).filter(Boolean).find(function(kassa) {
        return kassa && item && String(kassa.number) !== String(item.number);
      });
      if (mismatch) {
        return raw + " распознано как название кассы: " + getKassaComboText(item) + ". В строке также найден другой номер кассы (" + getKassaComboText(mismatch) + "), но при конфликте номер/название приоритет отдан названию.";
      }
      return raw + " распознано как название кассы: " + getKassaComboText(item) + ".";
    }

    function findKassaNameMatchesInLine(line) {
      const source = String(line || "");
      const lower = source.toLowerCase();
      const matches = [];
      getKassaLookupSource().forEach(function(item) {
        [item && item.name].concat(getKassaAliases(item)).filter(Boolean).forEach(function(name) {
          const value = String(name || "").trim();
          if (value.length < 3) return;
          const index = lower.indexOf(value.toLowerCase());
          if (index === -1) return;
          matches.push({
            start: index,
            end: index + value.length,
            className: "kassa-name",
            text: source.slice(index, index + value.length),
            detail: describeLogKassaName(item, source.slice(index, index + value.length), line)
          });
        });
      });
      return matches;
    }

    function getTicketLogMatches(line) {
      const source = String(line || "");
      const matches = [];
      const numberRe = /\b\d[\d\s.,]*\d\b|\b\d\b/g;
      let match;
      while ((match = numberRe.exec(source)) !== null) {
        const raw = match[0];
        if (!/\d/.test(raw)) continue;
        matches.push({
          start: match.index,
          end: match.index + raw.length,
          className: "number",
          text: raw,
          detail: describeLogNumber(raw, source)
        });
      }
      findKassaNameMatchesInLine(source).forEach(function(item) { matches.push(item); });
      matches.sort(function(a, b) {
        return a.start - b.start || (b.end - b.start) - (a.end - a.start);
      });
      const clean = [];
      matches.forEach(function(item) {
        if (clean.some(function(existing) { return item.start < existing.end && existing.start < item.end; })) return;
        clean.push(item);
      });
      return clean;
    }

    function appendTicketLogLine(container, line, index) {
      const row = document.createElement("div");
      row.className = "ticket-log-line";
      const prefix = document.createElement("span");
      prefix.className = "ticket-log-line-index";
      prefix.textContent = String(index + 1).padStart(2, "0") + ":";
      row.appendChild(prefix);
      const matches = getTicketLogMatches(line);
      let cursor = 0;
      matches.forEach(function(match) {
        if (match.start > cursor) row.appendChild(document.createTextNode(line.slice(cursor, match.start)));
        const token = document.createElement("span");
        token.className = "ticket-log-token " + match.className;
        token.textContent = line.slice(match.start, match.end);
        token.title = "Показать объяснение";
        token.addEventListener("click", function(event) {
          event.stopPropagation();
          if (ticketLogInfo) ticketLogInfo.textContent = match.detail;
        });
        row.appendChild(token);
        cursor = match.end;
      });
      if (cursor < line.length) row.appendChild(document.createTextNode(line.slice(cursor)));
      if (!line && !matches.length) row.appendChild(document.createTextNode("[пустая строка]"));
      container.appendChild(row);
    }

    function renderTicketLogPanel() {
      if (!ticketLogBody) return;
      const source = String(inputText && inputText.value || "");
      ticketLogBody.innerHTML = "";
      if (!source.trim()) {
        const empty = document.createElement("div");
        empty.className = "ticket-log-line";
        empty.textContent = "Исходный текст пустой.";
        ticketLogBody.appendChild(empty);
        if (ticketLogInfo) ticketLogInfo.textContent = "Введите тикет, чтобы увидеть построчный разбор.";
        return;
      }
      source.split(/\r?\n/).forEach(function(line, index) {
        appendTicketLogLine(ticketLogBody, line, index);
      });
      const parsed = ParserCore.parseTicket(source);
      const summary = [
        "Итог распознавания:",
        "ID: " + (parsed.id || UNKNOWN),
        "Дата/время: " + (parsed.dateTime || UNKNOWN),
        "Сумма: " + (parsed.amount || UNKNOWN),
        "Тип: " + (parsed.caseType || UNKNOWN),
        "Касса: " + (parsed.agent || UNKNOWN)
      ].join("\n");
      const summaryEl = document.createElement("div");
      summaryEl.className = "ticket-log-line";
      summaryEl.textContent = summary;
      ticketLogBody.appendChild(summaryEl);
      if (ticketLogInfo) ticketLogInfo.textContent = "Кликните по подсвеченному числу или названию, чтобы увидеть объяснение.";
    }

    function openTicketLogPanel() {
      renderTicketLogPanel();
      if (ticketLogBackdrop) ticketLogBackdrop.hidden = false;
    }

    function closeTicketLogPanel() {
      if (ticketLogBackdrop) ticketLogBackdrop.hidden = true;
    }

    function formatTicket(parsed) {
      const missingPrompt = getTicketMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      const lines = [
        withFallback(parsed.id, "ID"),
        withFallback(parsed.dateTime, "Дата время"),
        withFallback(parsed.amount, "Сумма"),
        withFallback(parsed.caseType, "Тип кейса")
      ];
      if (parsed.caseType === "Вывод" && parsed.code) {
        lines.push("Код " + parsed.code);
      }
      lines.push(withFallback(parsed.agent, "Касса"));
      /* Дополнительные поля оставлены в коде, но скрыты из тикета.
      const extraLines = [parsed.transaction, parsed.referral].filter(Boolean);

      if (extraLines.length > 0) {
        lines.push("", ...extraLines, parsed.geo || "РФ");
      }
      */

      return lines.join("\n");
    }

    // !RC
    const RC_AGENTS = [
      "Pulpy",
      "Premier",
      "Blade",
      "Monetra",
      "Paytronix",
      "Pay T",
      "PayT",
      "Boltik",
      "WolfCash",
      "Wolf Cash",
      "Pavidla",
      "Misutaaa",
      "Fastbet",
      "Gogen",
      "Nurison",
      "StormCash",
      "Sportlive",
      "Karolina",
      "SevenDep",
      "Gigant",
      "Aura",
      "Trustcash",
      "Trust cash",
      "SpiderTeam",
      "riplsent",
      "Starspay",
      "HeetsPay",
      "Heets Pay",
      "ExpressCash",
      "Express Cash",
      "GoldPay",
      "Famex",
      "Mbservice",
      "MB Service",
      "Polygon",
      "Red Wine",
      "RedWine",
      "Быстрый"
    ];

    function getAgentPrefix(agent) {
      const item = findKassaByNumberOrNameOrAlias(agent);
      if (item) return getKassaPrimaryTypeCode(item) || normalizeKassaTypeCode(item.type) || "AC";
      const normalizedAgent = normalizeText(agent).replace(/\s+/g, "");
      if (normalizedAgent === "mbkassarucash") return "RC";
      if (normalizedAgent === "mbkassakg") return "KG";
      if (normalizedAgent === "onemoredep" || normalizedAgent === "omd" || normalizedAgent === "onemoredepkg") return "OMD";
      const isRc = RC_AGENTS.some(function(rcAgent) {
        const normalizedRc = normalizeText(rcAgent).replace(/\s+/g, "");
        return normalizedRc === normalizedAgent || (normalizedRc.length >= 4 && normalizedAgent.indexOf(normalizedRc) !== -1);
      });
      return isRc ? "RC" : "AC";
    }

    function getCaseCode(caseType) {
      if (caseType === "Депозит") return "П1";
      if (caseType === "Вывод") return "П2";
      return "-------";
    }

    function getTicketPrefixByDirection(direction, agent) {
      const value = String(direction || "").trim();
      if (value === "Самопоиск" || value === "AC") return "AC";
      if (value === "Rucash" || value === "RC") return "RC";
      return getAgentPrefix(agent);
    }

    function formatTicketTitle(parsed, direction) {
      if (getTicketMissingPrompt(parsed)) return "Заголовок...";
      return [
        getTicketPrefixByDirection(direction, parsed.agent),
        getCaseCode(parsed.caseType),
        compactFallback(parsed.id)
      ].join(" ");
    }

    function formatTicketLine(parsed) {
      const missingPrompt = getTicketMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      return [
        compactFallback(parsed.id),
        withFallback(parsed.dateTime, "Дата время"),
        compactFallback(parsed.amount),
        compactFallback(parsed.caseType),
        compactFallback(parsed.agent)
      ].join(" ");
    }

    var ParserCore = Object.freeze({
      parseTicket: parseTicket,
      dictionaries: PARSER_DICTIONARIES,
      labels: FIELD_LABELS,
      unknownText: UNKNOWN
    });

    var TicketFormatter = Object.freeze({
      formatTicket: formatTicket,
      formatTicketTitle: formatTicketTitle,
      formatTicketLine: formatTicketLine
    });

    if (typeof window !== "undefined") {
      window.ParserCore = ParserCore;
      window.TicketFormatter = TicketFormatter;
    }

    /* Тут все, что связано с кнопками и экраном. */

    const inputText = document.getElementById("inputText");
    const ticketTitleOutput = document.getElementById("ticketTitleOutput");
    const ticketOutput = document.getElementById("ticketOutput");
    const ticketLineOutput = document.getElementById("ticketLineOutput");
    const youTrackParserBtn = document.getElementById("youTrackParserBtn");
    const executorSelect = document.getElementById("executorSelect");
    const YOUTRACK_TEMPLATE_URL = "https://youtrack.office.lan/newIssue?project=M1M&c=добавить+Доска+Support+Mobcash&c=Проект+Mobcash+Support+Mobcash&c=Статус+задачи+В+работе";
    const YOUTRACK_ASSIGNEE_URLS = {
      Alex: "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-&description=%5C-body-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%92+%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%B5&c=Assignee+smykov.a",
      Artem: "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-&description=%5C-body-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%92+%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%B5&c=Assignee+veryaskin.a",
      Denis: "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-&description=%5C-body-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%92+%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%B5&c=Assignee+feldman.d",
      Admin: "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-&description=%5C-body-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%92+%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%B5&c",
      Oleg: "https://youtrack.office.lan/newIssue?project=M1M&c=добавить+Доска+Support+Mobcash&c=Проект+Mobcash+Support+Mobcash&c=Статус+задачи+В+работе&c=Assignee+ОЛЕГ"
    };
    const YOUTRACK_DIRECTION_URLS = {
      Rucash: "https://youtrack.office.lan/newIssue?project=M1M&summary=-Title-RC-&description=%5C-Body-RC-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+RUCASH&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81",
      "Самопоиск": "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-ac-&description=%5C-body-ac-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+%D0%A1%D0%B0%D0%BC%D0%BE%D0%BF%D0%BE%D0%B8%D1%81%D0%BA&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81",
      AC: "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-ac-&description=%5C-body-ac-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+%D0%A1%D0%B0%D0%BC%D0%BE%D0%BF%D0%BE%D0%B8%D1%81%D0%BA&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81"
    };
    const YOUTRACK_EXECUTOR_ASSIGNEES = {
      Alex: "smykov.a",
      Artem: "veryaskin.a",
      Denis: "feldman.d",
      Oleg: "ОЛЕГ"
    };

    function appendYouTrackAssignee(url, executor) {
      const assignee = YOUTRACK_EXECUTOR_ASSIGNEES[String(executor || "")];
      if (assignee) url.searchParams.append("c", "Assignee " + assignee);
      return url;
    }

    const ASSIGNEE_EXECUTORS = new Set(["Alex", "Artem", "Denis", "Admin", "Oleg"]);
    const DEFAULT_SUPPORTS = [
      { name: "Mr. Nobody", url: YOUTRACK_TEMPLATE_URL },
      { name: "Alex", url: YOUTRACK_ASSIGNEE_URLS.Alex || YOUTRACK_TEMPLATE_URL },
      { name: "Artem", url: YOUTRACK_ASSIGNEE_URLS.Artem || YOUTRACK_TEMPLATE_URL },
      { name: "Denis", url: YOUTRACK_ASSIGNEE_URLS.Denis || YOUTRACK_TEMPLATE_URL },
      { name: "Admin", url: YOUTRACK_ASSIGNEE_URLS.Admin || YOUTRACK_TEMPLATE_URL },
      { name: "Oleg", url: YOUTRACK_ASSIGNEE_URLS.Oleg || YOUTRACK_TEMPLATE_URL }
    ];

    function readCustomSupports() {
      try {
        const parsed = JSON.parse(localStorage.getItem(SUPPORT_LIST_KEY) || "[]");
        return Array.isArray(parsed) ? parsed.filter(function(item) { return item && item.name; }) : [];
      } catch (error) {
        return [];
      }
    }

    function writeCustomSupports() {
      try { localStorage.setItem(SUPPORT_LIST_KEY, JSON.stringify(customSupports)); } catch (error) {}
    }

    function readHiddenSupports() {
      try {
        const parsed = JSON.parse(localStorage.getItem(SUPPORT_HIDDEN_KEY) || "[]");
        return new Set(Array.isArray(parsed) ? parsed.map(String) : []);
      } catch (error) {
        return new Set();
      }
    }

    function writeHiddenSupports() {
      try { localStorage.setItem(SUPPORT_HIDDEN_KEY, JSON.stringify(Array.from(hiddenSupports))); } catch (error) {}
    }

    function normalizeSupportKey(value) {
      return String(value || "").trim().toLowerCase();
    }

    function getDefaultSupportKeys() {
      return new Set(DEFAULT_SUPPORTS.map(function(item) { return normalizeSupportKey(item.name); }));
    }

    function getAllSupports() {
      const map = new Map();
      customSupports.concat(DEFAULT_SUPPORTS).forEach(function(item) {
        const name = String(item && item.name || "").trim();
        if (!name) return;
        map.set(normalizeSupportKey(name), { name: name, url: String(item.url || YOUTRACK_TEMPLATE_URL) });
      });
      return Array.from(map.values());
    }

    function getVisibleSupports() {
      return getAllSupports().filter(function(item) { return !hiddenSupports.has(normalizeSupportKey(item.name)); });
    }

    function rebuildSupportSelect(select, fallbackValue) {
      if (!select) return;
      const previous = select.value || fallbackValue || "Mr. Nobody";
      select.innerHTML = "";
      getVisibleSupports().forEach(function(item) {
        const option = document.createElement("option");
        option.value = item.name;
        option.textContent = item.name;
        select.appendChild(option);
        YOUTRACK_ASSIGNEE_URLS[item.name] = item.url || YOUTRACK_TEMPLATE_URL;
      });
      if (Array.from(select.options).some(function(option) { return option.value === previous; })) select.value = previous;
      else if (select.options.length) select.value = select.options[0].value;
    }

    function renderSupportOptions() {
      rebuildSupportSelect(executorSelect, "Mr. Nobody");
      rebuildSupportSelect(reserveExecutorSelect, "Mr. Nobody");
    }

    const DIRECTION_VALUES = Object.freeze({ security: "СБ", rucash: "Rucash", self: "Самопоиск" });
    const RESERVE_OUTPUT_MODE_LABELS = Object.freeze({ sb: "Хищения", ticket: "Тикет", useradmin: "Useradmin" });
    const RESERVE_OUTPUT_MODES = ["sb", "ticket", "useradmin"];

    function setSelectValueIfExists(select, value) {
      if (!select) return;
      const found = Array.from(select.options).some(function(option) { return option.value === value; });
      if (found) select.value = value;
    }

    function getDirectionByAgent(agent) {
      const item = findKassaByNumberOrNameOrAlias(agent);
      if (item) {
        if (hasKassaTypeCode(item, "RC") || hasKassaTypeCode(item, "KG") || hasKassaTypeCode(item, "OMD")) return DIRECTION_VALUES.rucash;
        if (hasKassaTypeCode(item, "AC")) return DIRECTION_VALUES.self;
      }
      const prefix = getAgentPrefix(agent);
      if (prefix === "RC" || prefix === "KG" || prefix === "OMD") return DIRECTION_VALUES.rucash;
      if (prefix === "AC") return DIRECTION_VALUES.self;
      return prefix ? DIRECTION_VALUES.rucash : DIRECTION_VALUES.self;
    }

    function updateTicketDirectionFromParsed() {
      setSelectValueIfExists(directionSelect, getDirectionByAgent(currentParsed && currentParsed.agent));
    }

    function updateReserveDirection() {
      setSelectValueIfExists(reserveDirectionSelect, DIRECTION_VALUES.security);
      if (reserveDirectionSelect) reserveDirectionSelect.disabled = true;
    }

    function getReserveOutputModeLabel() {
      return RESERVE_OUTPUT_MODE_LABELS[reserveOutputMode] || RESERVE_OUTPUT_MODE_LABELS.sb;
    }

    function updateReserveOutputModeSwitch() {
      if (!reserveOutputModeSwitch) return;
      if (!RESERVE_OUTPUT_MODES.includes(reserveOutputMode)) reserveOutputMode = "sb";
      reserveOutputModeSwitch.dataset.mode = reserveOutputMode;
      reserveOutputModeSwitch.setAttribute("aria-label", "Формат: " + getReserveOutputModeLabel());
    }

    function setReserveOutputMode(mode) {
      reserveOutputMode = RESERVE_OUTPUT_MODES.includes(mode) ? mode : "sb";
      updateReserveOutputModeSwitch();
      renderReserveFromState();
    }

    function toggleReserveOutputMode() {
      const index = RESERVE_OUTPUT_MODES.indexOf(reserveOutputMode);
      const next = RESERVE_OUTPUT_MODES[(index + 1) % RESERVE_OUTPUT_MODES.length] || "sb";
      setReserveOutputMode(next);
    }

    function chooseReserveOutputModeByClick(event) {
      if (!reserveOutputModeSwitch) return;
      const label = event.target && event.target.closest ? event.target.closest(".converter-mode-label") : null;
      if (label && label.dataset && label.dataset.mode) {
        setReserveOutputMode(label.dataset.mode);
        return;
      }
      const rect = reserveOutputModeSwitch.getBoundingClientRect();
      const part = Math.max(0, Math.min(2, Math.floor((event.clientX - rect.left) / (rect.width / RESERVE_OUTPUT_MODES.length))));
      setReserveOutputMode(RESERVE_OUTPUT_MODES[part] || "sb");
    }

    function addCustomSupport(name, url) {
      const cleanName = String(name || "").trim();
      const cleanUrl = String(url || "").trim();
      if (!cleanName || !cleanUrl) return false;
      const key = normalizeSupportKey(cleanName);
      const existing = customSupports.find(function(item) { return normalizeSupportKey(item.name) === key; });
      if (existing) existing.url = cleanUrl;
      else customSupports.push({ name: cleanName, url: cleanUrl });
      hiddenSupports.delete(key);
      writeCustomSupports();
      writeHiddenSupports();
      renderSupportOptions();
      return true;
    }

    function hideSupportByName(name) {
      const key = normalizeSupportKey(name);
      if (!key) return false;
      hiddenSupports.add(key);
      writeHiddenSupports();
      renderSupportOptions();
      return true;
    }
    const fieldsView = document.getElementById("fieldsView");
    const fieldSummary = document.getElementById("fieldSummary");
    const ticketLogBtn = document.getElementById("ticketLogBtn");
    const ticketLogBackdrop = document.getElementById("ticketLogBackdrop");
    const ticketLogCloseBtn = document.getElementById("ticketLogCloseBtn");
    const ticketLogBody = document.getElementById("ticketLogBody");
    const ticketLogInfo = document.getElementById("ticketLogInfo");
    const copyStatus = document.getElementById("copyStatus");
    const copyInputAction = document.getElementById("copyInputAction");
    const sectionTitle = document.getElementById("sectionTitle");
    const converterModeSwitch = document.getElementById("converterModeSwitch");
    const templateModeSwitch = document.getElementById("templateModeSwitch");
    const templateDownloadBtn = document.getElementById("templateDownloadBtn");
    const templateFolderBar = document.getElementById("templateFolderBar");
    const kassaModeSwitch = document.getElementById("kassaModeSwitch");
    const settingsModeBtn = document.getElementById("settingsModeBtn");
    const settingsPanel = document.getElementById("settingsPanel");
    const settingsModeToast = document.getElementById("settingsModeToast");
    const kassaUnsyncBadge = document.getElementById("kassaUnsyncBadge");
    const converterView = document.getElementById("converterView");
    const ticketWorkbench = document.getElementById("ticketWorkbench");
    const reserveWorkbench = document.getElementById("reserveWorkbench");
    const reserveInputText = document.getElementById("reserveInputText");
    const reservePlayerIdExtra = document.getElementById("reservePlayerIdExtra");
    const reserveTitleOutput = document.getElementById("reserveTitleOutput");
    const reserveOutput = document.getElementById("reserveOutput");
    const reserveLineOutput = document.getElementById("reserveLineOutput");
    const reserveFieldsView = document.getElementById("reserveFieldsView");
    const reserveFieldSummary = document.getElementById("reserveFieldSummary");
    const reserveExecutorSelect = document.getElementById("reserveExecutorSelect");
    const directionSelect = document.getElementById("directionSelect");
    const reserveDirectionSelect = document.getElementById("reserveDirectionSelect");
    const reserveOutputModeSwitch = document.getElementById("reserveOutputModeSwitch");
    const reserveYouTrackParserBtn = document.getElementById("reserveYouTrackParserBtn");
    const copyReserveInputAction = document.getElementById("copyReserveInputAction");
    const retentionWorkbench = document.getElementById("retentionWorkbench");
    const retentionInputText = document.getElementById("retentionInputText");
    const retentionKindSwitch = document.getElementById("retentionKindSwitch");
    const retentionTitleOutput = document.getElementById("retentionTitleOutput");
    const retentionOutput = document.getElementById("retentionOutput");
    const retentionLineOutput = document.getElementById("retentionLineOutput");
    const retentionFieldsView = document.getElementById("retentionFieldsView");
    const retentionFieldSummary = document.getElementById("retentionFieldSummary");
    const retentionYouTrackParserBtn = document.getElementById("retentionYouTrackParserBtn");
    const copyRetentionInputAction = document.getElementById("copyRetentionInputAction");
    const templatesView = document.getElementById("templatesView");
    const navConverterBtn = document.getElementById("navConverterBtn");
    const navTemplatesBtn = document.getElementById("navTemplatesBtn");
    const navKassaCheckerBtn = document.getElementById("navKassaCheckerBtn");
    const navKnowledgeBtn = document.getElementById("navKnowledgeBtn");
    const navAfterburnerBtn = document.getElementById("navAfterburnerBtn");
    const kassaCheckerView = document.getElementById("kassaCheckerView");
    const knowledgeBaseView = document.getElementById("knowledgeBaseView");
    const createDatabaseCardBtn = document.getElementById("createDatabaseCardBtn");
    const editDatabaseCardBtn = document.getElementById("editDatabaseCardBtn");
    const databaseCardsGrid = document.getElementById("databaseCardsGrid");
    const databaseCardsData = document.getElementById("databaseCardsData");
    const databaseModal = document.getElementById("databaseModal");
    const databaseModalTitle = document.getElementById("databaseModalTitle");
    const closeDatabaseModalBtn = document.getElementById("closeDatabaseModalBtn");
    const databaseTypeGrid = document.getElementById("databaseTypeGrid");
    const databaseCardForm = document.getElementById("databaseCardForm");
    const databaseCardTitle = document.getElementById("databaseCardTitle");
    const databaseCardContent = document.getElementById("databaseCardContent");
    const databaseCardAddress = document.getElementById("databaseCardAddress");
    const databaseCardFile = document.getElementById("databaseCardFile");
    const databaseCardFileLabel = document.getElementById("databaseCardFileLabel");
    const databaseCardFileName = document.getElementById("databaseCardFileName");
    const afterburnerView = document.getElementById("afterburnerView");
    const kassaSearch = document.getElementById("kassaSearch");
    const kassaAddBtn = document.getElementById("kassaAddBtn");
    const kassaHelpBtn = document.getElementById("kassaHelpBtn");
    const kassaHelpModal = document.getElementById("kassaHelpModal");
    const kassaMelbetMoreBtn = document.getElementById("kassaMelbetMoreBtn");
    const kassaMelbetHelpModal = document.getElementById("kassaMelbetHelpModal");
    const closeKassaMelbetHelpBtn = document.getElementById("closeKassaMelbetHelpBtn");
    const closeKassaHelpBtn = document.getElementById("closeKassaHelpBtn");
    const commandListBtn = document.getElementById("commandListBtn");
    const commandListModal = document.getElementById("commandListModal");
    const commandListBody = document.getElementById("commandListBody");
    const closeCommandListBtn = document.getElementById("closeCommandListBtn");
    const kassaLoadBtn = document.getElementById("kassaLoadBtn");
    const kassaFileInput = document.getElementById("kassaFileInput");
    const kassaResults = document.getElementById("kassaResults");
    const kassaDetails = document.getElementById("kassaDetails");
    const kassaDbVersionBadge = document.getElementById("kassaDbVersionBadge");
    const templateMenu = document.getElementById("templateMenu");
    const templateSearch = document.getElementById("templateSearch");
    const templateBoard = document.getElementById("templateBoard");
    const templateLoadBar = document.getElementById("templateLoadBar");
    const kassaLoadBar = document.getElementById("kassaLoadBar");
    const databaseLoadBar = document.getElementById("databaseLoadBar");
    const afterburnerLoadBar = document.getElementById("afterburnerLoadBar");
    const chooseDirBtn = document.getElementById("chooseDirBtn");
    const templateEditWrap = document.getElementById("templateEditWrap");
    const templateEditMenu = document.getElementById("templateEditMenu");
    const restoreStandardTemplatesBtn = document.getElementById("restoreStandardTemplatesBtn");
    const setStandardTemplatesBtn = document.getElementById("setStandardTemplatesBtn");
    const templateExpandSlot = document.getElementById("templateExpandSlot");
    const dirInput = document.getElementById("dirInput");
    const fallbackMsg = document.getElementById("fallbackMsg");
    const toggleTemplateExpandBtn = document.getElementById("toggleTemplateExpandBtn");
    const toggleTemplateTagsBtn = document.getElementById("toggleTemplateTagsBtn");
    const toggleTemplateSearchModeBtn = document.getElementById("toggleTemplateSearchModeBtn");
    const templateSearchModeLabel = document.getElementById("templateSearchModeLabel");
    const toggleDefaultTemplatesBtn = document.getElementById("toggleDefaultTemplatesBtn");
    const openConsoleBtn = document.getElementById("openConsoleBtn");
    const commentsContainer = document.querySelector(".comments-container");
    let consoleVisible = false;
    let savedCommentsText = "";
    let consoleLoadRunId = 0;
    const CONSOLE_HISTORY_KEY = "webL031ConsoleHistory";
    const CONSOLE_HISTORY_LIMIT = 500;
    try { localStorage.removeItem(CONSOLE_HISTORY_KEY); } catch (error) {}
    let consoleHistory = [];
    let pendingConsoleAction = null;
    let notesEnterCommandMode = false;
    let notesConsoleVisible = false;
    const SUPPORT_LIST_KEY = "webL031CustomSupports";
    const SUPPORT_HIDDEN_KEY = "webL031HiddenSupports";
    let customSupports = readCustomSupports();
    let hiddenSupports = readHiddenSupports();
    const defaultSupportKeys = getDefaultSupportKeys();
    customSupports = customSupports.filter(function(item) {
      return !defaultSupportKeys.has(normalizeSupportKey(item && item.name));
    });
    defaultSupportKeys.forEach(function(key) { hiddenSupports.delete(key); });
    writeCustomSupports();
    writeHiddenSupports();
    const mainFieldOrder = ["id", "dateTime", "amount", "caseType", "agent"];
    const extraFieldOrder = ["code", "transaction", "referral"];
    const TICKET_DRAFT_KEY = "webL025TicketDraft";
    const RESERVE_DRAFT_KEY = "webL031ReserveDraft";
    const EXECUTOR_KEY = "webL025Executor";
    const CONVERTER_MODE_KEY = "webL031ConverterMode";
    const RETENTION_UNLOCK_KEY = "webL031RetentionUnlocked";
    const RETENTION_DRAFT_KEY = "webL031RetentionDraft";
    let retentionUnlocked = true;
    try { localStorage.setItem(RETENTION_UNLOCK_KEY, "1"); } catch (error) {}
    let retentionKind = (function(){ try { return JSON.parse(localStorage.getItem("webL031RetentionSettings") || "{}").kind || "freebet"; } catch(error) { return "freebet"; } })();
    let currentRetentionParsed = { requestNumber: "", melbetId: "", bonus: "", fsCount: "", sourceType: "" };
    const KASSA_MODE_KEY = "webL031KassaMode";
    const SYNC_DATE_KEY = "webL031SyncDate";
    let currentParsed = emptyParsedTicket();
    let currentReserveParsed = null;
    let currentEditingField = null;
    let currentReserveEditingField = null;
    let autoTransformTimer = null;
    let reserveTransformTimer = null;
    let templateFiles = [];
    let loadedTemplateFiles = [];
    let currentTemplateIndex = 0;
    let templateShowTags = true;
    let templateExpandAll = false;
    let templateSearchMode = "Расширенный";
    let standardTemplatesEnabled = false;
    let standardTemplatesActive = false;
    let templateInstallStandardMode = false;
    const TEMPLATE_FAVORITES_KEY = "webL031TemplateFavorites";
    const TEMPLATE_FAVORITES_FOLDER = "Избранное";

    function readTemplateFavorites() {
      try {
        const parsed = JSON.parse(localStorage.getItem(TEMPLATE_FAVORITES_KEY) || "{}");
        const sanitize = function(list) {
          return Array.isArray(list) ? list.filter(function(item) {
            return item && typeof item.text === "string" && item.text.trim();
          }).map(function(item) {
            return {
              tag: item.tag ? String(item.tag) : null,
              text: String(item.text),
              folder: item.folder ? String(item.folder) : "Без папки",
              label: item.label ? String(item.label) : ""
            };
          }) : [];
        };
        return { standard: sanitize(parsed.standard), loading: sanitize(parsed.loading) };
      } catch (error) {
        return { standard: [], loading: [] };
      }
    }

    function writeTemplateFavorites() {
      try { localStorage.setItem(TEMPLATE_FAVORITES_KEY, JSON.stringify(templateFavorites)); } catch (error) {}
    }

    let templateFavorites = readTemplateFavorites();
    let kassaDatabaseVersion = EMBEDDED_KASSA_DATABASE.version || "";
    let kassaData = Array.isArray(EMBEDDED_KASSA_DATABASE.rows) ? EMBEDDED_KASSA_DATABASE.rows.slice() : [];
    let kassaArchive = Array.isArray(EMBEDDED_KASSA_DATABASE.archive) ? EMBEDDED_KASSA_DATABASE.archive.slice() : [];
    let kassaFilterMode = localStorage.getItem(KASSA_MODE_KEY) || "all";
    let kassaArchiveMode = false;
    let kassaDeleteMode = false;
    let kassaDeleteSelection = new Set();
    let kassaRestoreMode = false;
    let kassaRestoreSelection = new Set();
    let kassaArchivePreviousTheme = null;
    let kassaEditMode = false;
    let kassaCreateMode = false;
    let kassaCreateDraft = null;
    let kassaAliasRevealKey = null;
    let kassaAliasRevealItem = null;
    let kassaNameClickCount = 0;
    let kassaNameClickTimer = null;
    let pendingKassaOverwriteItem = null;
    let currentKassaDetailsItem = null;
    let kassaUnsynced = false;
    let kassaSyncing = false;
    applyRucashManagerRule(kassaData);
    applyRucashManagerRule(kassaArchive);
    applyDefaultKassaAliases(kassaData);
    applyDefaultKassaAliases(kassaArchive);
    let databaseCards = readDatabaseCards();
    let activeDatabaseType = null;
    let databaseEditMode = false;
    let activeDatabaseEditCardId = null;
    let activeView = "knowledge";
    let settingsModeActive = document.body.dataset.settingsMode === "1";
    let settingsGearDisabled = document.body.dataset.settingsGearDisabled === "1";
    const SETTINGS_NAV_BUTTONS = [navTemplatesBtn, navConverterBtn, navKassaCheckerBtn, navKnowledgeBtn, navAfterburnerBtn].filter(Boolean);
    let converterMode = "tickets";
    let reserveOutputMode = "sb";
    let passiveTemplateSearch = false;
    let currentTemplateFolder = null;
    let templateFolderDragSuppressClick = false;
    const navClickCounters = { templates: 0, converter: 0, knowledge: 0, afterburner: 0 };
    let versionClickCount = 0;
    let versionClickTimer = null;
    // && Четыре клика по этим пунктам открывают временные внешние ссылки.
    const navQuadClickLinks = {
      templates: "https://ya.ru/",
      converter: "https://www.google.com/",
      knowledge: "https://ru.wikipedia.org/",
      afterburner: "https://habr.com/ru/feed/"
    };


    const DEFAULT_STANDARD_TEMPLATE_SOURCES = [
      {
            "label": "Депозит",
            "folder": "Депозит",
            "text": "[30мин]\nВаша операция на данный момент обрабатывается, скоро будет выполнена. Стандартное время обработки от 1 до 30 минут\n\nВаша заявка на модерации, скоро рассмотрят\n\n[взял]\nВзял данный вопрос в работу, сейчас буду разбираться\n\n[намодер]\nНа данный момент ваша заявка на модерации, я попрошу оператора ускорить рассмотрение\n\nСейчас попрошу оператора ускорить зачисление\n\nПришлите пожалуйста ваш id и чек pdf\n\nПришлите пожалуйста скриншот из истории переводов вашего банка, где будет виден данный перевод. А также скриншот самой операции из банка\n\nДело в том, что активная заявка на вывод блокирует депозит. Либо нужно дождаться одобрения вывода, либо отменить его на сайте. После этого напишите пожалуйста мне, зачислим депозит\n\n[актуал]\nПодскажите, на данный момент вопрос еще актуален?\n\n[выпол]\nВаша операция на данный момент выполнена, спасибо за ожидание\n\n[инструкдеп]\nВы можете пополнить игровой счет через данный бот @mbkassa_rucash_bot. Для этого:\n1. Нажмите Пополнить\n2. Выберите подходящий для вас метод пополнения\n3. Если метод принимает только чеки PDF, то удостоверьтесь что ваш банк дает чеки именно в таком формате\n4. Укажите сумму пополнения\n5. Вам придут реквизиты в виде Номер телефона и банк, по которым нужно перевести средства\n6. После оплаты по реквизитам нажмите Оплатил и далее прикрепите чек в заявку\n7. Ожидайте модерацию депозита до 30 минут\n\nПопрошу оператора ускорить выдачу реквизитов\n\nДля дополнительной проверки, пришлите пожалуйста чек в pdf по данной операции\n\n[видео]\nДля дополнительной проверки, пришлите пожалуйста видео, в котором видно, как вы заходите в онлайн банк с начального экрана, далее в банке нужно зайти в профиль (Информация об аккаунте), чтобы было видно имя и номер телефона и показать чек по данной операции. Видео можно сделать с помощью записи экрана\n\n[видеоKarol]\nДля проверки платежа нужна дополнительная информация. Запишите пожалуйста видео с помощью записи экрана по этому шаблону:\n1. Открываете магазин приложений (например, PlayMarket, RuStore, App Store)\n2. Оттуда переходите в ваше приложение банка\n3️. Выбираете перевод и открываете справку об операции\n4. Передайте пожалуйста данное видео нам\n\nПонимаю, что видеозапись может показаться лишним шагом, но на самом деле она необходима для подтверждения операции. Это стандартная процедура, запрашивается по инициативе платёжного партнёра и направлена исключительно на защиту ваших средств. Если платёж действительно был совершен — запись займёт не более пары минут и позволит оперативно завершить проверку. Благодарю за понимание\n\n[ID]\nПришлите пожалуйста ваш номер счета Melbet (ID)\n\nПодскажите пожалуйста, данная заявка была создана через Бот или через систему на Сайте/Приложении?"
      },
      {
            "label": "Вывод",
            "folder": "Вывод",
            "text": "[48час]\nВаша заявка на вывод находится в обработке. Время ожидания зачисления - до 48 часов\n\n[24час]\nВаша заявка на вывод была одобрена оператором. Время ожидания зачисления - до 24 (в редких случаях 48) часов\n\nК сожалению на данной кассе возникли временные технические трудности, которые мы постепенно решаем. Как только разберемся с ними, вам зачислят все средства\n\n[инструк]\nДля создания заявки на вывод:\n1. На сайте перейдите в раздел «Выводы» и выберите метод CБП TG.\n2. Укажите город (в большинстве случаев — Москва) и выберите ту же кассу, через которую ранее производилось пополнение.\n3. Введите сумму и подтвердите операцию с помощью кода подтверждения из SMS.\n4. После создания заявки в личном кабинете (в разделе Запросы на вывод) она будет на модерации. Примерно через 15 минут станет доступна кнопка «Получить код».\n5. Нажмите на неё и скопируйте код вывода.\n6. В боте @mbkassa_rucash_bot нажмите кнопку «Вывести», выберите ту же кассу, что и на сайте (вы ее можете увидеть в сообщение с кодом на сайте), и введите 4-х буквенный код вывода\n\nДля подтверждения вывода необходимо использовать 4-буквенный код, который отображается на сайте после одобрения заявки.\nЭтот код появляется в разделе «Выводы» — в окне активной заявки, под кнопкой «Получить код». Сначала необходимо нажать эту кнопку, после чего отобразится нужный код.\n⚠️ Обратите внимание: код из SMS нужен только для создания заявки на сайте. Он не подходит для подтверждения вывода в боте.\nПожалуйста, введите именно 4-буквенный код с сайта — это обязательный шаг для передачи заявки в обработку\n\nВы можете отменить вывод, если он еще не подтвержден, в вашем аккаунте в разделе Запросы на вывод\n\nВывод не прошёл, поскольку на сайте и в боте выбраны разные кассы. Для успешного проведения операции необходимо, чтобы касса в боте совпадала с той, которую вы указали при создании заявки на сайте.\nПожалуйста, создайте новую заявку на сайте, выбрав правильную кассу, а затем в боте при подтверждении вывода обязательно укажите ту же кассу.\nЕсли потребуется помощь с оформлением заявки или выбором кассы — готов помочь\n\n[взят]\nВаш вывод был взят в работу оператором. После этого средства были списаны со счета и заявка исчезла из пула запросов. Все в порядке, ожидайте пожалуйста зачисления\n\nПришлите, пожалуйста, выписку по счету в PDF за период с ХХ.ХХ до максимально возможной даты. Это поможет отследить движение средств\n\nЗаявка направлена в платёжную систему. Если она оформлена корректно и код был отправлен актуальный — она будет принята в обработку. Зачисление произойдёт автоматически после подтверждения\n\n[часть]\nВывод может приходить частями, все в порядке. Ожидайте пожалуйста остатка выплаты\n\n[код]\nПришлите пожалуйста скриншот сообщения с кодом из сайта/приложения. Вы можете его найти в разделе Запросы на вывод, нажав Получить код\n\n[ускор]\nПередал информацию оператору. Вывод по данной заявке будет ускорен\n\n[ускор2]\nСейчас поторопил оператора. Зачисление средств по выводу будет ускорено\n\n[модерац]\nВсе в порядке, ваша заявка на модерации. Обычно модерация проходит по несколько часов, так как заявка находится в очереди, которую оператор постепенно проверяет. Максимальное время модерации - 24 часа (но это очень редко)\n\n[обработ]\nВаша заявка в очереди на обработку, кассе нужно время на проверку прошлых заявок. Как только он дойдет до вашей заявки, сразу возьмет ее в работу\n\n[вочереди]\nС данной заявкой все в порядке, она была подтверждена, сейчас в очереди на оплату\n\n[работа]\nВаша заявка была одобрена оператором, после этого ему нужно время на работу над ней. Это может занять от 30 минут до 24 часов, в зависимости от загруженности кассы\n\n[нетакасса]\nДело в том, что вы создали заявку в боте не на ту кассу, которая была указана в сообщении с кодом. Создайте пожалуйста заявку с этим кодом в боте на кассу --. Дополнительно ничего не спишется, отменять ничего не требуется\n\n[скринссайт]\nПришлите пожалуйста скриншот из раздела Запросы на вывод на сайте/приложении Melbet (Вывести - Запросы на вывод)\n\n[кодзаявк]\nПодскажите по какой заявке обращаетесь? Пришлите пожалуйста код заявки для проверки\n\n\n"
      },
      {
            "label": "Общие",
            "folder": "Общие",
            "text": "[ссыль]\nПо данной ссылке вы найдете информацию об актуальных розыгрышах и акциях\nhttps://t.me/rucash_online\n\n[очки]\nПоинты - бонусы за пополнения и участие в акциях. По ним будет автоматический розыгрыш с призом - фрибет\n\n[билеты]\nПо данным билетам будет автоматический розыгрыш. Вы можете найти информацию по розыгрышам по данной ссылке https://t.me/rucash_online\n\nЗа каждый депозит гарантированно вы получаете наш билет, который может быть одного из трёх типов:\nОбычный билет — шанс выиграть 100 рублей.\nЗолотой билет — шанс выиграть 1000 рублей.\nПлатиновый билет — шанс выиграть 5000 рублей.\n\n[какой?]\nРасскажите пожалуйста, по какому вопросу обращаетесь?\n\n[насайт]\nК сожалению, я могу помочь только по вопросам кассовых платежей RUCASH (в боте). По этому вопросу обратитесь, пожалуйста, в поддержку Melbet (на сайте или в приложении)\n\nПопробуйте перезапустить бота. Для этого удалите и заблокируйте его, а затем заново запустите @mbkassa_rucash_bot\n\nДело в том, что вы создали 2 заявки на пополнение одновременно, вам прислали 2 реквизита на перевод, вы оплатили один из них, отправили чек, а он прикрепился к другой заявке, не к той, что вы оплатили. Прикрепите пожалуйста чек к нужной заявке\n\nПодскажите, на каком этапе вы столкнулись с трудностями?\n\n[голос]\nК сожалению нет возможности прослушать голосовые сообщения.\nОпишите, пожалуйста, суть вопроса текстом, чтобы можно было разобраться в ситуации\n\nРешение по этому вопросу принимает администратор — обработка зависит только от его стороны. Сейчас важно дождаться итогового ответа, со стороны поддержи нет возможности повлиять на скорость рассмотрения и результат, поскольку решение вашего вопроса только в компетенции администратора. Как только решение будет принято, вы получите ответ\n\n[cменить]\nЗайдите пожалуйста в раздел Профиль в боте (Под кнопками Пополнение и Вывод), нажмите Профиль, далее Сменить номер счета и введите верный \n\nЗайдите пожалуйста на Сайт или Приложение Melbet (не бот в telegram), в раздел Управление счетом (из главного меню) или История операций (из раздела История) и сделайте скриншот экрана\n\nДело в том, что деньги поступили на счет, который был у вас указан в профиле бота. Напишите пожалуйста в поддержку сайта для восстановления доступа к данному аккаунту. Затем вы можете поменять номер счета в боте\n\n[скрнid]\nПришлите пожалуйста ваш номер счета (ID), а также скриншот с номером счета (ID) из вашего аккаунта на Сайте / Приложении\n\n[реки]\nСоздайте пожалуйста новую заявку на пополнение на другую кассу. Будут выданы более подходящие реквизиты\n\n[опрос]\nПредлагаем вам полностью анонимно оценить работу поддержки (по желанию). Все ответы учитываются и помогают развитию проекта\n👉 https://forms.gle/bw4evQCbzmqrnN2g9\n\n[На почту]\nПрикрепите пожалуйста файл в сообщение к данной электронной почте: Support.rucash@proton.me\nТемой письма укажите строго ваш ID(номер аккаунта)\n❗️Обратите пожалуйста внимание, что эта не почта для создания обращений и кроме файла туда нельзя что-то писать ❗️\nВы можете туда прикрепить файл в формате pdf, скриншот или видео\n\n[ПРОКСИ]\nЕсли есть проблемы с прикреплением файла, вы можете воспользоваться прокси сервером, встроенным в бот. Для этого: перейдите в бот @mbkassa_rucash_bot, введите команду /start, после чего выберите Да, и включите прокси. Затем попробуйте повторно прикрепить файл\n\n\n\n"
      },
      {
            "label": "Возражения",
            "folder": "Возражения",
            "text": "[задерж]\nПонимаю ваше беспокойство, задержка с выводом может вызывать вопросы — всё нормально, такие заявки продолжают обрабатываться в порядке очереди. Иногда система требует больше времени на подтверждение, особенно при повышенной нагрузке  \n\nИнформация передана в кассу, вопрос в очереди на обработку\nСроки зачисления на данном этапе не фиксированы, но кейс остаётся на контроле\nНапомню дополнительно, как только появится движение — дам знать\n\n[нетновой]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\nСо стороны поддержки могу только передавать информацию и отслеживать статус обращения. Решение по заявке в компетенции кассы, доступ к системе зачислений или вывода у меня отсутствует \n\nЕсли бы я мог, с радостью бы ускорил вашу выплату. При этом время обработки зависит не только от нас, но и от платежной системы. Со своей стороны мы делаем все возможное для ускорения вывода средств\n\nНа данный момент у кассы наблюдаются трудности с выплатой всех выводов. Стараемся сделать все, что бы ускорить ваш вывод\n\nКак только поступит новая информация — вы сразу получите ответ. Повторные сообщения не влияют на скорость рассмотрения\n\nНе могу озвучить гарантии или сроки — решение по таким вопросам принимается индивидуально после проверки. Моя задача — сопровождать вас в процессе и передавать всю информацию дальше\n\n[работаем]\nК сожалению, не могу точно сказать по времени. На данный момент работаем над данным вопросом \n\n"
      },
      {
            "label": "Завершение",
            "folder": "Завершение",
            "text": "[спс]\nСпасибо за обращение!\n\n[рад]\nРад, что вопрос решился. Хорошего вечера!\n\nВсегда готов помочь с вопросами. Обращайтесь при необходимости\n\n[благ]\nБлагодарю за обращение. Если потребуется дополнительная помощь — остаюсь на связи\n\nПришлите, пожалуйста, скриншот истории ваших зачислений и выводов с вашего аккаунта MelBet. Обязательно во всем разберемся\n\n[нетинфы]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\nКак только поступит новая информация — вы сразу получите ответ. Повторные сообщения не влияют на скорость рассмотрения\n\nНе могу озвучить гарантии или сроки — решение по таким вопросам принимается индивидуально после проверки. Моя задача — сопровождать вас в процессе и передавать всю информацию дальше\n\n[отказ]\nК сожалению с нашей стороны нет возможности вернуть ваш депозит. Обратитесь пожалуйста в свой банк через офис и сообщите, что перевод был сделан по ошибке. Нужно отправить запрос на возврат средств получателю. Банк сам отменить перевод не может, деньги возвращаются только с согласия получателя. Если он отказывается - пишите заявление и вопрос решается через суд. Сохраните чек или скриншот перевода\n\n[нетбанк]\nПеревод был отправлен не на тот банк, который указан в реквизитах. Зачисление возможно только при точном соблюдении всех данных, включая наименование банка. В текущей ситуации платёж поступил на счёт в другой кредитной организации, система не может его обработать. Рекомендую обратиться в ваш банк и подать запрос на отзыв перевода как ошибочного. Возврат возможен только при согласии получателя — это регулируется условиями межбанковского обмена. Если получатель отказывается вернуть средства, вопрос решается через заявление в правоохранительные органы или в суд. Сохраните чек или выписку с деталями перевода — это понадобится для обращения.\n\n[нетчек]\nВаш чек не был прикреплен вовремя после оплаты, поэтому ваша заявка на пополнение была закрыта автоматически системой как неоплаченная. Оплата уже поступила после закрытия заявки, поэтому зачисление не поступило вам на баланс. К сожалению, пополнение без заявки невозможно технически. Со своей стороны передавал апелляцию по вашему платежу, однако она была отклонена контрагентом\n\n[нетопл]\nПлатёж не может быть зачислен — реквизиты действуют строго в течение 15 минут с момента выдачи. Если оплата была произведена позже или чек приложен с задержкой, обработка невозможна: система автоматически отклоняет такие транзакции, и доступ к заявке утрачивается. Обратитесь в свой банк через офис и сообщите, что перевод был сделан по ошибке. Нужно отправить запрос на возврат средств получателю. Банк сам отменить перевод не может, деньги возвращаются только с согласия получателя. Если он отказывается - пишите заявление и вопрос решается через суд. Сохраните чек или скриншот перевода"
      },
      {
            "label": "BotOleg",
            "folder": "BotOleg",
            "text": "[вопросы?]\nПодскажите, остались ли у вас дополнительные вопросы?\n\n[холд]\nВзял данный вопрос в работу, сейчас буду разбираться. Отпишу при появлении результата\n\n[через1час]\nДля решения данного вопроса платежной системе понадобится время. Создайте пожалуйста новое обращение через 1 час в случае, если вопрос еще не будет решен\n\n[нетответ]\nПредоставьте пожалуйста запрашиваемую информацию при следующем обращении в бот, так как она необходима для решения вопроса\n\n[алексу]\nПредоставьте пожалуйста запрашиваемую информацию в этот чат - @mbkasssa_support\n\n[передал]\nПередал данную информацию оператору. Сейчас по ней ведется работа\n\n[готово]\nРад, что ваш вопрос решился, хорошего дня!\n\n[готово2]\nСпасибо за обращение! Если остались дополнительные вопросы, напишите пожалуйста\n\n[OneВыв]\nК сожалению на данный момент у кассы наблюдаются затруднения с выплатами из-за резкого ухудшения интернета и работы сервисов в регионах РФ. Сейчас ищем пути решения этой проблемы. Проблема временная и как только будет решена, обязательно выплата поступит. Приносим извинение за задержку\n\n[OneДеп]\nК сожалению сейчас есть затруднения с оперативным решением вопросов на данной кассе из-за резкого ухудшения интернета и работы сервисов в регионах России. Но данный кейс остается в работе, и как только найдем решение проблемы, будет обязательно рассмотрен. Приносим извинение за возможную задержку\n\n[закрыт]\nЗакрываю данное обращение. Если вопрос еще актуален или остаются дополнительные вопросы, создайте пожалуйста новое обращение. Хорошего дня!\n\n/cat\n\n"
      },
      {
            "label": "Некаскад",
            "folder": "Некаскад",
            "text": "[id, чек, касса]\nПришлите пожалуйста ваш номер счета (ID), чек по данной операции и название кассы пополнения (бота, через который пополнили)\n\n[id, сумма, касса вывода] \nПришлите пожалуйста ваш номер счета (ID), сумму вывода и название кассы вывода (бота, через который вы создали заявку на вывод)\n\n[взял] \nВзял данный вопрос в работу, сейчас буду разбираться\n\n[передал] \nИнформация передана в кассу, вопрос в очереди на обработку.\nСроки зачисления на данном этапе не фиксированы, но кейс остаётся на контроле.\nНапомню дополнительно, как только появится движение — дам знать\n\n[работаем]\nПередал данную информацию, оператор сейчас по ней работает\n\n[не знаю срок]\nК сожалению, не могу точно сказать по времени решения. На данный момент работаем над данным вопросом\n\n[нет инфы]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\n[насайт] \nПо данному вопросу напишите пожалуйста в поддержку на Сайте / Приложении\n\n[ID]\nПришлите пожалуйста ваш номер счета Melbet (ID)\n\n[KG?] \nПодскажите, данная заявка была создана через кассу (бот) MBKASSA_KG (@MBKASSA_BOT)?\n\n[язык]\nСкажите пожалуйста на каком языке к вам обращаться?\n\n[какой?]\nРасскажите пожалуйста, по какому вопросу обращаетесь?\n\n[актуально?]\nПодскажите, на данный момент вопрос еще актуален?\n\n[рекчей]\nПодскажите, вы реквизиты на пополнение (номер карты на которую перевести) получали в боте или на сайте / приложении?\n\n\n\n\n\n\n"
      },
      {
            "label": "Reddy",
            "folder": "Reddy",
            "text": "[48часов]\nЗаявка на вывод в пределах регламентных сроков - 48 часов. Порекомендуйте игроку дождаться выплаты. Если срок будет нарушен, создайте пожалуйста повторное обращение\n\n[Отказчек]\nИгрок не прикрепил чек в заявку вовремя/в нужном формате. Зачислить не получится. Порекомендуйте игроку обратиться в банк для оформления запроса на возврат средств\n\n[Успех]\nДепозит был зачислен. Предоставляю транзакцию зачисления \n\n[Вывели]\nПо данной заявке было выведено, предоставляю доказательства\n\n[Мобильные]\nПо данной кассе не работаем, создайте пожалуйста обращение в соответствующий чат - Мобильные кассы (Основной)\n\n[Выписка]\nЗапросите пожалуйста у игрока выписку по банковскому счету за период с XX:XX до максимально возможной даты\n\n[Видео]\nДля проверки требуется видео от клиента:\n1. Процесс входа в банковское приложение (двухфакторная аутентификация или биометрия, далее отображение имени и номера счёта).\n2. Переход в историю транзакций и поиск нужной операции (по сумме, получателю, дате и времени).\n3. Подтверждение деталей платежа: сумма, реквизиты получателя и точное время перевода должны быть чётко видны.\n\n[Недал30]\nПользователь не предоставил запрошенную информацию течение 30 дней с момента запроса. Без указанных данных проведение дальнейшей проверки невозможно. В связи с этим закрываем обращение как неполучившее ответ от игрока.\n\n[Скринзаявки]\nЗапросите пожалуйста у игрока скриншот из бота, через который было пополнение. На данном скриншоте должен быть показан номер заявки в формате #111 111; а также скриншот с прикрепленным чеком\n\n[Профиль]\nЗапросите у игрока скриншот из раздела Профиль из бота,  котором была заявка на пополнение\n\n[Забанен]\nДанный пользователь заблокирован со стороны сайта, с нашей стороны технически невозможно зачислить. Игроку необходимо уточнить причины блокировки на сайте. Если удастся разблокировать, напишите пожалуйста\n\n[Шаблон]\nЗаявка создана не по шаблону, пересоздайте пожалуйста\n\n[Нетответ]\nПока что агент не предоставил информацию по данной заявке\n\n[Нетинфы]\nПока что запрашиваемая информация не поступала\n\n[Взяли]\nВзяли в работу\n\n\n\n"
      },
      {
            "label": "Poligon",
            "folder": "Poligon",
            "text": "\nПривет, сегодня можем пойти поработать на полигон. Напиши, во сколько будет удобно\n\nПривет, сегодня тебя записали на полигон, но к сожалению сегодня не получится. Давай я тебя перенесу на завтра, если подскажешь время, когда тебе будет удобно?\n\nСейчас пришлю ссылку на чат, можно через нее зайти\n\nПришли пожалуйста свои рабочие реквизиты \n\n[реки]\nРеквизиты нужно отправлять в формате:\nНомер телефона\nБанк\nФИО получателя\n\n[triger]\n/polygon_trigger\n\nХорошо, теперь можем брать заявки от игроков, готов?\n\nПополни игрока через тимкеш по номеру счета\n\nПополнять нужно по сумме пополнения с бонусом, но без копеек\n\nИгрок указал неверный номер аккаунта, пополнить не получится пока. Он напишет в поддержку и я пришлю верный номер\n\nДа, пока что ожидаем заявки\n\n[лимит]\nСколько сейчас осталось на кассе?\n\nПополнил игрока через приложение?\n\nНа оплату у игрока есть 15 минут\n\nДа, ждем пока игрок прикрепит чек в заявку\n\nНе пополняйте пока игрок не пришлет чек\n\n[end]\nНа сегодня заканчиваем, спасибо за работу. Сейчас можешь выходить из чата, на следующий полигон можешь записаться через своего менеджера\n\nНа сегодня заканчиваем, спасибо за работу. На следующий полигон можешь записаться через своего менеджера"
      },
      {
            "label": "PLG Команды",
            "folder": "PLG Команды",
            "text": "[triger]\n/polygon_trigger \n\n/polygon_trigger 62\n\n/polygon_trigger 138\n\n/polygon_trigger 259\n\n/polygon_status\n\n/polygon_stop \n\n[утром]\n/polygon_stop_all\n\n/polygon_list\n\n"
      },
      {
            "label": "PLG Обучение",
            "folder": "PLG Обучение",
            "text": "Сейчас пройдем быстрый экскурс по работе в Полигоне\n\nПришли скриншот из тимкеша\n\nЛимит - это деньги, которые есть на кассе\nБаланс - это оборот твоей кассы (сколько денег выдал игрокам)\n\nДавай объясню суть работы на полигоне\n\nВ чат Полигона в телеграме будут приходить заявки на пополнение на 500 - 3000 рублей, нужно будет выдавать на эти заявки реквизиты. Затем, клиент оплатит по ним и пришлет чек. Тебе надо будет проверить зачисление по чеку и если все пришло, то пополнить игрока\n\nСейчас буду объяснять каждый пункт\n\nЕсли есть вопросы - задавай\n\nДавай разберемся как приходят заявки и как выдавать реквизиты\n\n[/1]\nПосле выдачи реквизитов, клиент в течение 15 минут должен оплатить заявку, после чего в чат придет сообщение с чеком от клиента\n\n[/2]\nЗатем надо зайти в Тимкеш, нажать на \"Принять\", ввести номер счета игрока и сумму пополнения с учетом бонуса без копеек и нажать на кнопку \"ПОДТВЕРДИТЬ\"\n\nТолько обязательно проверь, пришли ли деньги на карту\n\nПосле зачисления в Тимкеше нужно нажать Галочку в заявке. А если перевода не было, то Крестик\n\nЕсть ли сейчас вопросы?\n\nБонус уже учтен в сумме пополнения, вот откуда берется бонус:\nПосле того, как придет заявка на депозит, стартует отсчет на выдачу реквизитов. Чем дольше выдаются реквизиты - тем больше бонус к пополнению\nКаждая секунда = 5 копеек\nТо есть, если пополнение на 1000 и бонус 3.12 рубля, к пополнению будет 1003 рубля\n\nХорошо, теперь можем брать заявки от игроков, есть сейчас время?\n\nТогда давай сегодня обучение закончим, заявки будем брать в другой день. Напиши своему менеджеру, чтобы записали на другой день\n\n[/да]\nХорошо, в таком случае начнем, сейчас добавлю в чат\n\nПришли свои рабочие реквизиты\n\nСейчас я создам пробную заявку, выдай на неё реквизиты\n\nРеквизиты нужно отправлять в формате:\nНомер телефона\nБанк\nФИО получателя\n\nХорошо, теперь можем брать заявки от игроков, готов?\n\n\n\n\n"
      }
];

    function cloneStandardTemplateSources(sources) {
      return (Array.isArray(sources) ? sources : []).map(function(source) {
        return {
          label: String(source && source.label || ""),
          folder: String(source && source.folder || source && source.label || ""),
          text: String(source && source.text || "")
        };
      });
    }

    // --------------НАЧАЛО СТАНДАРТНЫХ ШАБЛОНОВ ------------
    let STANDARD_TEMPLATE_SOURCES = [
  {
    "label": "Депозит",
    "folder": "Депозит",
    "text": "[30мин]\nВаша операция на данный момент обрабатывается, скоро будет выполнена. Стандартное время обработки от 1 до 30 минут\n\nВаша заявка на модерации, скоро рассмотрят\n\n[взял]\nВзял данный вопрос в работу, сейчас буду разбираться\n\n[намодер]\nНа данный момент ваша заявка на модерации, я попрошу оператора ускорить рассмотрение\n\nСейчас попрошу оператора ускорить зачисление\n\nПришлите пожалуйста ваш id и чек pdf\n\nПришлите пожалуйста скриншот из истории переводов вашего банка, где будет виден данный перевод. А также скриншот самой операции из банка\n\nДело в том, что активная заявка на вывод блокирует депозит. Либо нужно дождаться одобрения вывода, либо отменить его на сайте. После этого напишите пожалуйста мне, зачислим депозит\n\n[актуал]\nПодскажите, на данный момент вопрос еще актуален?\n\n[выпол]\nВаша операция на данный момент выполнена, спасибо за ожидание\n\n[инструкдеп]\nВы можете пополнить игровой счет через данный бот @mbkassa_rucash_bot. Для этого:\n1. Нажмите Пополнить\n2. Выберите подходящий для вас метод пополнения\n3. Если метод принимает только чеки PDF, то удостоверьтесь что ваш банк дает чеки именно в таком формате\n4. Укажите сумму пополнения\n5. Вам придут реквизиты в виде Номер телефона и банк, по которым нужно перевести средства\n6. После оплаты по реквизитам нажмите Оплатил и далее прикрепите чек в заявку\n7. Ожидайте модерацию депозита до 30 минут\n\nПопрошу оператора ускорить выдачу реквизитов\n\nДля дополнительной проверки, пришлите пожалуйста чек в pdf по данной операции\n\n[видео]\nДля дополнительной проверки, пришлите пожалуйста видео, в котором видно, как вы заходите в онлайн банк с начального экрана, далее в банке нужно зайти в профиль (Информация об аккаунте), чтобы было видно имя и номер телефона и показать чек по данной операции. Видео можно сделать с помощью записи экрана\n\n[видеоKarol]\nДля проверки платежа нужна дополнительная информация. Запишите пожалуйста видео с помощью записи экрана по этому шаблону:\n1. Открываете магазин приложений (например, PlayMarket, RuStore, App Store)\n2. Оттуда переходите в ваше приложение банка\n3️. Выбираете перевод и открываете справку об операции\n4. Передайте пожалуйста данное видео нам\n\nПонимаю, что видеозапись может показаться лишним шагом, но на самом деле она необходима для подтверждения операции. Это стандартная процедура, запрашивается по инициативе платёжного партнёра и направлена исключительно на защиту ваших средств. Если платёж действительно был совершен — запись займёт не более пары минут и позволит оперативно завершить проверку. Благодарю за понимание\n\n[ID]\nПришлите пожалуйста ваш номер счета Melbet (ID)\n\nПодскажите пожалуйста, данная заявка была создана через Бот или через систему на Сайте/Приложении?"
  },
  {
    "label": "Вывод",
    "folder": "Вывод",
    "text": "[48час]\nВаша заявка на вывод находится в обработке. Время ожидания зачисления - до 48 часов\n\n[24час]\nВаша заявка на вывод была одобрена оператором. Время ожидания зачисления - до 24 (в редких случаях 48) часов\n\nК сожалению на данной кассе возникли временные технические трудности, которые мы постепенно решаем. Как только разберемся с ними, вам зачислят все средства\n\n[инструк]\nДля создания заявки на вывод:\n1. На сайте перейдите в раздел «Выводы» и выберите метод CБП TG.\n2. Укажите город (в большинстве случаев — Москва) и выберите ту же кассу, через которую ранее производилось пополнение.\n3. Введите сумму и подтвердите операцию с помощью кода подтверждения из SMS.\n4. После создания заявки в личном кабинете (в разделе Запросы на вывод) она будет на модерации. Примерно через 15 минут станет доступна кнопка «Получить код».\n5. Нажмите на неё и скопируйте код вывода.\n6. В боте @mbkassa_rucash_bot нажмите кнопку «Вывести», выберите ту же кассу, что и на сайте (вы ее можете увидеть в сообщение с кодом на сайте), и введите 4-х буквенный код вывода\n\nДля подтверждения вывода необходимо использовать 4-буквенный код, который отображается на сайте после одобрения заявки.\nЭтот код появляется в разделе «Выводы» — в окне активной заявки, под кнопкой «Получить код». Сначала необходимо нажать эту кнопку, после чего отобразится нужный код.\n⚠️ Обратите внимание: код из SMS нужен только для создания заявки на сайте. Он не подходит для подтверждения вывода в боте.\nПожалуйста, введите именно 4-буквенный код с сайта — это обязательный шаг для передачи заявки в обработку\n\nВы можете отменить вывод, если он еще не подтвержден, в вашем аккаунте в разделе Запросы на вывод\n\nВывод не прошёл, поскольку на сайте и в боте выбраны разные кассы. Для успешного проведения операции необходимо, чтобы касса в боте совпадала с той, которую вы указали при создании заявки на сайте.\nПожалуйста, создайте новую заявку на сайте, выбрав правильную кассу, а затем в боте при подтверждении вывода обязательно укажите ту же кассу.\nЕсли потребуется помощь с оформлением заявки или выбором кассы — готов помочь\n\n[взят]\nВаш вывод был взят в работу оператором. После этого средства были списаны со счета и заявка исчезла из пула запросов. Все в порядке, ожидайте пожалуйста зачисления\n\nПришлите, пожалуйста, выписку по счету в PDF за период с ХХ.ХХ до максимально возможной даты. Это поможет отследить движение средств\n\nЗаявка направлена в платёжную систему. Если она оформлена корректно и код был отправлен актуальный — она будет принята в обработку. Зачисление произойдёт автоматически после подтверждения\n\n[часть]\nВывод может приходить частями, все в порядке. Ожидайте пожалуйста остатка выплаты\n\n[код]\nПришлите пожалуйста скриншот сообщения с кодом из сайта/приложения. Вы можете его найти в разделе Запросы на вывод, нажав Получить код\n\n[ускор]\nПередал информацию оператору. Вывод по данной заявке будет ускорен\n\n[ускор2]\nСейчас поторопил оператора. Зачисление средств по выводу будет ускорено\n\n[модерац]\nВсе в порядке, ваша заявка на модерации. Обычно модерация проходит по несколько часов, так как заявка находится в очереди, которую оператор постепенно проверяет. Максимальное время модерации - 24 часа (но это очень редко)\n\n[обработ]\nВаша заявка в очереди на обработку, кассе нужно время на проверку прошлых заявок. Как только он дойдет до вашей заявки, сразу возьмет ее в работу\n\n[вочереди]\nС данной заявкой все в порядке, она была подтверждена, сейчас в очереди на оплату\n\n[работа]\nВаша заявка была одобрена оператором, после этого ему нужно время на работу над ней. Это может занять от 30 минут до 24 часов, в зависимости от загруженности кассы\n\n[нетакасса]\nДело в том, что вы создали заявку в боте не на ту кассу, которая была указана в сообщении с кодом. Создайте пожалуйста заявку с этим кодом в боте на кассу --. Дополнительно ничего не спишется, отменять ничего не требуется\n\n[скринссайт]\nПришлите пожалуйста скриншот из раздела Запросы на вывод на сайте/приложении Melbet (Вывести - Запросы на вывод)\n\n[кодзаявк]\nПодскажите по какой заявке обращаетесь? Пришлите пожалуйста код заявки для проверки\n\n\n"
  },
  {
    "label": "Общие",
    "folder": "Общие",
    "text": "[ссыль]\nПо данной ссылке вы найдете информацию об актуальных розыгрышах и акциях\nhttps://t.me/rucash_online\n\n[очки]\nПоинты - бонусы за пополнения и участие в акциях. По ним будет автоматический розыгрыш с призом - фрибет\n\n[билеты]\nПо данным билетам будет автоматический розыгрыш. Вы можете найти информацию по розыгрышам по данной ссылке https://t.me/rucash_online\n\nЗа каждый депозит гарантированно вы получаете наш билет, который может быть одного из трёх типов:\nОбычный билет — шанс выиграть 100 рублей.\nЗолотой билет — шанс выиграть 1000 рублей.\nПлатиновый билет — шанс выиграть 5000 рублей.\n\n[какой?]\nРасскажите пожалуйста, по какому вопросу обращаетесь?\n\n[насайт]\nК сожалению, я могу помочь только по вопросам кассовых платежей RUCASH (в боте). По этому вопросу обратитесь, пожалуйста, в поддержку Melbet (на сайте или в приложении)\n\nПопробуйте перезапустить бота. Для этого удалите и заблокируйте его, а затем заново запустите @mbkassa_rucash_bot\n\nДело в том, что вы создали 2 заявки на пополнение одновременно, вам прислали 2 реквизита на перевод, вы оплатили один из них, отправили чек, а он прикрепился к другой заявке, не к той, что вы оплатили. Прикрепите пожалуйста чек к нужной заявке\n\nПодскажите, на каком этапе вы столкнулись с трудностями?\n\n[голос]\nК сожалению нет возможности прослушать голосовые сообщения.\nОпишите, пожалуйста, суть вопроса текстом, чтобы можно было разобраться в ситуации\n\nРешение по этому вопросу принимает администратор — обработка зависит только от его стороны. Сейчас важно дождаться итогового ответа, со стороны поддержи нет возможности повлиять на скорость рассмотрения и результат, поскольку решение вашего вопроса только в компетенции администратора. Как только решение будет принято, вы получите ответ\n\n[cменить]\nЗайдите пожалуйста в раздел Профиль в боте (Под кнопками Пополнение и Вывод), нажмите Профиль, далее Сменить номер счета и введите верный \n\nЗайдите пожалуйста на Сайт или Приложение Melbet (не бот в telegram), в раздел Управление счетом (из главного меню) или История операций (из раздела История) и сделайте скриншот экрана\n\nДело в том, что деньги поступили на счет, который был у вас указан в профиле бота. Напишите пожалуйста в поддержку сайта для восстановления доступа к данному аккаунту. Затем вы можете поменять номер счета в боте\n\n[скрнid]\nПришлите пожалуйста ваш номер счета (ID), а также скриншот с номером счета (ID) из вашего аккаунта на Сайте / Приложении\n\n[реки]\nСоздайте пожалуйста новую заявку на пополнение на другую кассу. Будут выданы более подходящие реквизиты\n\n[опрос]\nПредлагаем вам полностью анонимно оценить работу поддержки (по желанию). Все ответы учитываются и помогают развитию проекта\n👉 https://forms.gle/bw4evQCbzmqrnN2g9\n\n[На почту]\nПрикрепите пожалуйста файл в сообщение к данной электронной почте: Support.rucash@proton.me\nТемой письма укажите строго ваш ID(номер аккаунта)\n❗️Обратите пожалуйста внимание, что эта не почта для создания обращений и кроме файла туда нельзя что-то писать ❗️\nВы можете туда прикрепить файл в формате pdf, скриншот или видео\n\n[ПРОКСИ]\nЕсли есть проблемы с прикреплением файла, вы можете воспользоваться прокси сервером, встроенным в бот. Для этого: перейдите в бот @mbkassa_rucash_bot, введите команду /start, после чего выберите Да, и включите прокси. Затем попробуйте повторно прикрепить файл\n\n\n\n"
  },
  {
    "label": "Возражения",
    "folder": "Возражения",
    "text": "[задерж]\nПонимаю ваше беспокойство, задержка с выводом может вызывать вопросы — всё нормально, такие заявки продолжают обрабатываться в порядке очереди. Иногда система требует больше времени на подтверждение, особенно при повышенной нагрузке  \n\nИнформация передана в кассу, вопрос в очереди на обработку\nСроки зачисления на данном этапе не фиксированы, но кейс остаётся на контроле\nНапомню дополнительно, как только появится движение — дам знать\n\n[нетновой]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\nСо стороны поддержки могу только передавать информацию и отслеживать статус обращения. Решение по заявке в компетенции кассы, доступ к системе зачислений или вывода у меня отсутствует \n\nЕсли бы я мог, с радостью бы ускорил вашу выплату. При этом время обработки зависит не только от нас, но и от платежной системы. Со своей стороны мы делаем все возможное для ускорения вывода средств\n\nНа данный момент у кассы наблюдаются трудности с выплатой всех выводов. Стараемся сделать все, что бы ускорить ваш вывод\n\nКак только поступит новая информация — вы сразу получите ответ. Повторные сообщения не влияют на скорость рассмотрения\n\nНе могу озвучить гарантии или сроки — решение по таким вопросам принимается индивидуально после проверки. Моя задача — сопровождать вас в процессе и передавать всю информацию дальше\n\n[работаем]\nК сожалению, не могу точно сказать по времени. На данный момент работаем над данным вопросом \n\n"
  },
  {
    "label": "Завершение",
    "folder": "Завершение",
    "text": "[спс]\nСпасибо за обращение!\n\n[рад]\nРад, что вопрос решился. Хорошего вечера!\n\nВсегда готов помочь с вопросами. Обращайтесь при необходимости\n\n[благ]\nБлагодарю за обращение. Если потребуется дополнительная помощь — остаюсь на связи\n\nПришлите, пожалуйста, скриншот истории ваших зачислений и выводов с вашего аккаунта MelBet. Обязательно во всем разберемся\n\n[нетинфы]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\nКак только поступит новая информация — вы сразу получите ответ. Повторные сообщения не влияют на скорость рассмотрения\n\nНе могу озвучить гарантии или сроки — решение по таким вопросам принимается индивидуально после проверки. Моя задача — сопровождать вас в процессе и передавать всю информацию дальше\n\n[отказ]\nК сожалению с нашей стороны нет возможности вернуть ваш депозит. Обратитесь пожалуйста в свой банк через офис и сообщите, что перевод был сделан по ошибке. Нужно отправить запрос на возврат средств получателю. Банк сам отменить перевод не может, деньги возвращаются только с согласия получателя. Если он отказывается - пишите заявление и вопрос решается через суд. Сохраните чек или скриншот перевода\n\n[нетбанк]\nПеревод был отправлен не на тот банк, который указан в реквизитах. Зачисление возможно только при точном соблюдении всех данных, включая наименование банка. В текущей ситуации платёж поступил на счёт в другой кредитной организации, система не может его обработать. Рекомендую обратиться в ваш банк и подать запрос на отзыв перевода как ошибочного. Возврат возможен только при согласии получателя — это регулируется условиями межбанковского обмена. Если получатель отказывается вернуть средства, вопрос решается через заявление в правоохранительные органы или в суд. Сохраните чек или выписку с деталями перевода — это понадобится для обращения.\n\n[нетчек]\nВаш чек не был прикреплен вовремя после оплаты, поэтому ваша заявка на пополнение была закрыта автоматически системой как неоплаченная. Оплата уже поступила после закрытия заявки, поэтому зачисление не поступило вам на баланс. К сожалению, пополнение без заявки невозможно технически. Со своей стороны передавал апелляцию по вашему платежу, однако она была отклонена контрагентом\n\n[нетопл]\nПлатёж не может быть зачислен — реквизиты действуют строго в течение 15 минут с момента выдачи. Если оплата была произведена позже или чек приложен с задержкой, обработка невозможна: система автоматически отклоняет такие транзакции, и доступ к заявке утрачивается. Обратитесь в свой банк через офис и сообщите, что перевод был сделан по ошибке. Нужно отправить запрос на возврат средств получателю. Банк сам отменить перевод не может, деньги возвращаются только с согласия получателя. Если он отказывается - пишите заявление и вопрос решается через суд. Сохраните чек или скриншот перевода"
  },
  {
    "label": "BotOleg",
    "folder": "BotOleg",
    "text": "[вопросы?]\nПодскажите, остались ли у вас дополнительные вопросы?\n\n[холд]\nВзял данный вопрос в работу, сейчас буду разбираться. Отпишу при появлении результата\n\n[через1час]\nДля решения данного вопроса платежной системе понадобится время. Создайте пожалуйста новое обращение через 1 час в случае, если вопрос еще не будет решен\n\n[нетответ]\nПредоставьте пожалуйста запрашиваемую информацию при следующем обращении в бот, так как она необходима для решения вопроса\n\n[алексу]\nПредоставьте пожалуйста запрашиваемую информацию в этот чат - @mbkasssa_support\n\n[передал]\nПередал данную информацию оператору. Сейчас по ней ведется работа\n\n[готово]\nРад, что ваш вопрос решился, хорошего дня!\n\n[готово2]\nСпасибо за обращение! Если остались дополнительные вопросы, напишите пожалуйста\n\n[OneВыв]\nК сожалению на данный момент у кассы наблюдаются затруднения с выплатами из-за резкого ухудшения интернета и работы сервисов в регионах РФ. Сейчас ищем пути решения этой проблемы. Проблема временная и как только будет решена, обязательно выплата поступит. Приносим извинение за задержку\n\n[OneДеп]\nК сожалению сейчас есть затруднения с оперативным решением вопросов на данной кассе из-за резкого ухудшения интернета и работы сервисов в регионах России. Но данный кейс остается в работе, и как только найдем решение проблемы, будет обязательно рассмотрен. Приносим извинение за возможную задержку\n\n[закрыт]\nЗакрываю данное обращение. Если вопрос еще актуален или остаются дополнительные вопросы, создайте пожалуйста новое обращение. Хорошего дня!\n\n/cat\n\n"
  },
  {
    "label": "Некаскад",
    "folder": "Некаскад",
    "text": "[id, чек, касса]\nПришлите пожалуйста ваш номер счета (ID), чек по данной операции и название кассы пополнения (бота, через который пополнили)\n\n[id, сумма, касса вывода] \nПришлите пожалуйста ваш номер счета (ID), сумму вывода и название кассы вывода (бота, через который вы создали заявку на вывод)\n\n[взял] \nВзял данный вопрос в работу, сейчас буду разбираться\n\n[передал] \nИнформация передана в кассу, вопрос в очереди на обработку.\nСроки зачисления на данном этапе не фиксированы, но кейс остаётся на контроле.\nНапомню дополнительно, как только появится движение — дам знать\n\n[работаем]\nПередал данную информацию, оператор сейчас по ней работает\n\n[не знаю срок]\nК сожалению, не могу точно сказать по времени решения. На данный момент работаем над данным вопросом\n\n[нет инфы]\nК сожалению, пока нет новой информации по вашему вопросу. Я держу ситуацию под контролем и сразу сообщу вам, как только появятся новости. Спасибо за ваше терпение\n\n[насайт] \nПо данному вопросу напишите пожалуйста в поддержку на Сайте / Приложении\n\n[ID]\nПришлите пожалуйста ваш номер счета Melbet (ID)\n\n[KG?] \nПодскажите, данная заявка была создана через кассу (бот) MBKASSA_KG (@MBKASSA_BOT)?\n\n[язык]\nСкажите пожалуйста на каком языке к вам обращаться?\n\n[какой?]\nРасскажите пожалуйста, по какому вопросу обращаетесь?\n\n[актуально?]\nПодскажите, на данный момент вопрос еще актуален?\n\n[рекчей]\nПодскажите, вы реквизиты на пополнение (номер карты на которую перевести) получали в боте или на сайте / приложении?\n\n\n\n\n\n\n"
  },
  {
    "label": "Reddy",
    "folder": "Reddy",
    "text": "[48часов]\nЗаявка на вывод в пределах регламентных сроков - 48 часов. Порекомендуйте игроку дождаться выплаты. Если срок будет нарушен, создайте пожалуйста повторное обращение\n\n[Отказчек]\nИгрок не прикрепил чек в заявку вовремя/в нужном формате. Зачислить не получится. Порекомендуйте игроку обратиться в банк для оформления запроса на возврат средств\n\n[Успех]\nДепозит был зачислен. Предоставляю транзакцию зачисления \n\n[Вывели]\nПо данной заявке было выведено, предоставляю доказательства\n\n[Мобильные]\nПо данной кассе не работаем, создайте пожалуйста обращение в соответствующий чат - Мобильные кассы (Основной)\n\n[Выписка]\nЗапросите пожалуйста у игрока выписку по банковскому счету за период с XX:XX до максимально возможной даты\n\n[Видео]\nДля проверки требуется видео от клиента:\n1. Процесс входа в банковское приложение (двухфакторная аутентификация или биометрия, далее отображение имени и номера счёта).\n2. Переход в историю транзакций и поиск нужной операции (по сумме, получателю, дате и времени).\n3. Подтверждение деталей платежа: сумма, реквизиты получателя и точное время перевода должны быть чётко видны.\n\n[Недал30]\nПользователь не предоставил запрошенную информацию течение 30 дней с момента запроса. Без указанных данных проведение дальнейшей проверки невозможно. В связи с этим закрываем обращение как неполучившее ответ от игрока.\n\n[Скринзаявки]\nЗапросите пожалуйста у игрока скриншот из бота, через который было пополнение. На данном скриншоте должен быть показан номер заявки в формате #111 111; а также скриншот с прикрепленным чеком\n\n[Профиль]\nЗапросите у игрока скриншот из раздела Профиль из бота,  котором была заявка на пополнение\n\n[Забанен]\nДанный пользователь заблокирован со стороны сайта, с нашей стороны технически невозможно зачислить. Игроку необходимо уточнить причины блокировки на сайте. Если удастся разблокировать, напишите пожалуйста\n\n[Шаблон]\nЗаявка создана не по шаблону, пересоздайте пожалуйста\n\n[Нетответ]\nПока что агент не предоставил информацию по данной заявке\n\n[Нетинфы]\nПока что запрашиваемая информация не поступала\n\n[Взяли]\nВзяли в работу\n\n\n\n"
  },
  {
    "label": "Poligon",
    "folder": "Poligon",
    "text": "\nПривет, сегодня можем пойти поработать на полигон. Напиши, во сколько будет удобно\n\nПривет, сегодня тебя записали на полигон, но к сожалению сегодня не получится. Давай я тебя перенесу на завтра, если подскажешь время, когда тебе будет удобно?\n\nСейчас пришлю ссылку на чат, можно через нее зайти\n\nПришли пожалуйста свои рабочие реквизиты \n\n[реки]\nРеквизиты нужно отправлять в формате:\nНомер телефона\nБанк\nФИО получателя\n\n[triger]\n/polygon_trigger\n\nХорошо, теперь можем брать заявки от игроков, готов?\n\nПополни игрока через тимкеш по номеру счета\n\nПополнять нужно по сумме пополнения с бонусом, но без копеек\n\nИгрок указал неверный номер аккаунта, пополнить не получится пока. Он напишет в поддержку и я пришлю верный номер\n\nДа, пока что ожидаем заявки\n\n[лимит]\nСколько сейчас осталось на кассе?\n\nПополнил игрока через приложение?\n\nНа оплату у игрока есть 15 минут\n\nДа, ждем пока игрок прикрепит чек в заявку\n\nНе пополняйте пока игрок не пришлет чек\n\n[end]\nНа сегодня заканчиваем, спасибо за работу. Сейчас можешь выходить из чата, на следующий полигон можешь записаться через своего менеджера\n\nНа сегодня заканчиваем, спасибо за работу. На следующий полигон можешь записаться через своего менеджера"
  },
  {
    "label": "PLG Команды",
    "folder": "PLG Команды",
    "text": "[triger]\n/polygon_trigger \n\n/polygon_trigger 62\n\n/polygon_trigger 138\n\n/polygon_trigger 259\n\n/polygon_status\n\n/polygon_stop \n\n[утром]\n/polygon_stop_all\n\n/polygon_list\n\n"
  },
  {
    "label": "PLG Обучение",
    "folder": "PLG Обучение",
    "text": "Сейчас пройдем быстрый экскурс по работе в Полигоне\n\nПришли скриншот из тимкеша\n\nЛимит - это деньги, которые есть на кассе\nБаланс - это оборот твоей кассы (сколько денег выдал игрокам)\n\nДавай объясню суть работы на полигоне\n\nВ чат Полигона в телеграме будут приходить заявки на пополнение на 500 - 3000 рублей, нужно будет выдавать на эти заявки реквизиты. Затем, клиент оплатит по ним и пришлет чек. Тебе надо будет проверить зачисление по чеку и если все пришло, то пополнить игрока\n\nСейчас буду объяснять каждый пункт\n\nЕсли есть вопросы - задавай\n\nДавай разберемся как приходят заявки и как выдавать реквизиты\n\n[/1]\nПосле выдачи реквизитов, клиент в течение 15 минут должен оплатить заявку, после чего в чат придет сообщение с чеком от клиента\n\n[/2]\nЗатем надо зайти в Тимкеш, нажать на \"Принять\", ввести номер счета игрока и сумму пополнения с учетом бонуса без копеек и нажать на кнопку \"ПОДТВЕРДИТЬ\"\n\nТолько обязательно проверь, пришли ли деньги на карту\n\nПосле зачисления в Тимкеше нужно нажать Галочку в заявке. А если перевода не было, то Крестик\n\nЕсть ли сейчас вопросы?\n\nБонус уже учтен в сумме пополнения, вот откуда берется бонус:\nПосле того, как придет заявка на депозит, стартует отсчет на выдачу реквизитов. Чем дольше выдаются реквизиты - тем больше бонус к пополнению\nКаждая секунда = 5 копеек\nТо есть, если пополнение на 1000 и бонус 3.12 рубля, к пополнению будет 1003 рубля\n\nХорошо, теперь можем брать заявки от игроков, есть сейчас время?\n\nТогда давай сегодня обучение закончим, заявки будем брать в другой день. Напиши своему менеджеру, чтобы записали на другой день\n\n[/да]\nХорошо, в таком случае начнем, сейчас добавлю в чат\n\nПришли свои рабочие реквизиты\n\nСейчас я создам пробную заявку, выдай на неё реквизиты\n\nРеквизиты нужно отправлять в формате:\nНомер телефона\nБанк\nФИО получателя\n\nХорошо, теперь можем брать заявки от игроков, готов?\n\n\n\n\n"
  }
];
    // ------------КОНЕЦ СТАНДАРТНЫХ ШАБЛОНОВ---------------

    const STANDARD_TEMPLATE_CACHE_KEY = "webL031StandardTemplatesCache";

    function readStandardTemplateCache() {
      try {
        const raw = localStorage.getItem(STANDARD_TEMPLATE_CACHE_KEY);
        if (raw === null) return null;
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? cloneStandardTemplateSources(parsed) : null;
      } catch (error) {
        return null;
      }
    }

    function writeStandardTemplateCache() {
      try {
        localStorage.setItem(STANDARD_TEMPLATE_CACHE_KEY, JSON.stringify(cloneStandardTemplateSources(STANDARD_TEMPLATE_SOURCES)));
      } catch (error) {}
    }

    const cachedStandardTemplateSources = readStandardTemplateCache();
    if (cachedStandardTemplateSources !== null) {
      STANDARD_TEMPLATE_SOURCES = cachedStandardTemplateSources;
    } else if (STANDARD_TEMPLATE_SOURCES.length) {
      writeStandardTemplateCache();
    }

    const RESERVE_DEFAULT_REASON = "Игрок прислал фейковый чек";
    const RESERVE_FIELD_LABELS = {
      id: "ID игрока",
      amount: "Сумма",
      currency: "Валюта",
      currencyCode: "Код валюты",
      transaction: "Транзакция",
      dateTime: "Дата время",
      caseType: "Тип кейса",
      caseCode: "Код кейса",
      fg: "ФГ",
      fgName: "FG Name",
      cashboxNumber: "Номер кассы",
      cashboxName: "Название кассы",
      cashboxTitle: "Касса в заголовке",
      cashboxCombo: "Комбо кассы",
      reason: "Причина"
    };
    const reserveFieldOrder = ["id", "amount", "currencyCode", "transaction", "dateTime", "cashboxCombo", "cashboxNumber", "cashboxName", "fg", "reason"];
    const RESERVE_REQUIRED_FIELDS = ["id", "amount", "cashboxName"];
    const RESERVE_INPUT_LABELS = {
      id: "ID",
      amount: "сумму",
      cashboxName: "название кассы"
    };

    function getReserveMissingField(parsed) {
      for (let i = 0; i < RESERVE_REQUIRED_FIELDS.length; i += 1) {
        const key = RESERVE_REQUIRED_FIELDS[i];
        if (!parsed || !parsed[key]) return key;
      }
      return null;
    }

    function getReserveMissingPrompt(parsed) {
      const missingKey = getReserveMissingField(parsed);
      return missingKey ? "Введите " + (RESERVE_INPUT_LABELS[missingKey] || RESERVE_FIELD_LABELS[missingKey] || missingKey) : null;
    }

    function emptyParsedReserve() {
      return {
        id: null,
        amount: null,
        currency: null,
        currencyCode: null,
        transaction: null,
        dateTime: null,
        caseType: null,
        caseCode: null,
        fg: null,
        fgName: null,
        cashboxNumber: null,
        cashboxName: null,
        cashboxTitle: null,
        cashboxSourceTitle: null,
        cashboxCombo: null,
        dbCurrency: null,
        reason: RESERVE_DEFAULT_REASON
      };
    }

    if (!currentReserveParsed) currentReserveParsed = emptyParsedReserve();

    function normalizeReserveAmount(value) {
      const source = String(value || "")
        .replace(/\u00a0/g, " ")
        .replace(/\s+/g, " ")
        .trim();
      if (!source) return null;
      return source.replace(/([,.])00\s*$/, "");
    }

    function parseReserveCurrency(value) {
      const source = String(value || "").trim();
      const match = source.match(/^(.*?)\s*\(([^)]+)\)\s*$/);
      if (!match) return { currency: source || null, currencyCode: null };
      return { currency: match[1].trim() || null, currencyCode: match[2].trim() || null };
    }

    function normalizeReserveDateTime(value) {
      const source = String(value || "").trim();
      const parsed = parseDateTime(source, new Date());
      return parsed.value || source || null;
    }

    function normalizeReserveCase(caseCode) {
      const code = String(caseCode || "").trim().toUpperCase();
      if (code === "П1") return "Депозит";
      if (code === "П2") return "Вывод";
      return null;
    }

    function parseReserveFgNumber(value) {
      const source = String(value || "").replace(/\u00a0/g, " ").trim();
      const match = source.match(/\b\d{3,}\b/);
      return match ? match[0] : null;
    }

    function parseReserveFg(value) {
      const source = String(value || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
      if (!source) return { number: null, name: null };
      const match = source.match(/^\s*(\d{3,})\s*(.*?)\s*$/);
      if (!match) return { number: parseReserveFgNumber(source), name: null };
      return {
        number: match[1] || null,
        name: match[2] ? match[2].trim() : null
      };
    }

    function cleanReserveCashboxTitle(value) {
      return String(value || "")
        .replace(/\s+/g, " ")
        .replace(/\s*\b(?:ID|Игрок|Номер\s+сч[её]та)\b\s*[:#-]?\s*\d{8,14}\s*$/i, "")
        .trim();
    }

    function stripReserveCityFromCashbox(value) {
      const source = cleanReserveCashboxTitle(value);
      if (!source) return null;
      const parts = source.split(/\s+-\s+/);
      return (parts.length > 1 ? parts.slice(1).join(" - ") : source).trim() || null;
    }

    function splitReserveNameAndId(value) {
      const source = cleanReserveCashboxTitle(value);
      const match = String(value || "").trim().match(/^(.*?)(?:\s+)(\d{8,14})\s*$/s);
      if (!match) return { title: source || null, name: stripReserveCityFromCashbox(source), id: null };
      const title = cleanReserveCashboxTitle(match[1]);
      return { title: title || null, name: stripReserveCityFromCashbox(title), id: match[2] || null };
    }

    function getReserveKassaSource() {
      return getKassaLookupSource();
    }

    function findReserveKassaByNumber(number) {
      return findKassaByNumber(number);
    }

    function findReserveKassaByName(name) {
      return findKassaByNameOrAlias(name);
    }

    function findReserveKassaInText(text) {
      const cleanText = String(text || "")
        .split(/\r?\n+/)
        .filter(function(line) { return !/^\s*Метод\s+оплаты\s*:/i.test(line); })
        .join(" ");
      return findKassaInText(cleanText);
    }

    function formatReserveCashboxCombo(parsed) {
      if (!parsed) return null;
      if (parsed.cashboxNumber || parsed.cashboxName || parsed.fg) {
        return getKassaComboText({ number: parsed.cashboxNumber, name: parsed.cashboxName || parsed.cashboxTitle, fg: parsed.fg });
      }
      return null;
    }

    function applyReserveKassaInfo(parsed) {
      if (!parsed) return parsed;
      if (!parsed.cashboxSourceTitle && parsed.cashboxTitle) parsed.cashboxSourceTitle = parsed.cashboxTitle;
      const explicitMbKassaRucash = isMbKassaRucashText(parsed.cashboxName) || isMbKassaRucashText(parsed.cashboxTitle) || isMbKassaRucashText(parsed.cashboxSourceTitle);
      if (explicitMbKassaRucash) {
        parsed.cashboxNumber = null;
        parsed.cashboxName = "Mbkassa Rucash";
        parsed.cashboxTitle = "Mbkassa Rucash";
        parsed.cashboxSourceTitle = "Mbkassa Rucash";
        parsed.fg = null;
        parsed.cashboxCombo = "Mbkassa Rucash";
        parsed.dbCurrency = parsed.dbCurrency || "RUB";
        return parsed;
      }
      let item = findReserveKassaByNumber(parsed.cashboxNumber) || findReserveKassaByName(parsed.cashboxName || parsed.cashboxTitle);
      if (item) {
        parsed.cashboxNumber = item.number || parsed.cashboxNumber || null;
        parsed.cashboxName = item.name || parsed.cashboxName || null;
        parsed.cashboxTitle = item.name || parsed.cashboxTitle || parsed.cashboxName;
        parsed.fg = item.fg || parsed.fg || null;
        parsed.dbCurrency = item.currency || parsed.dbCurrency || null;
      }
      if (!parsed.cashboxName && parsed.cashboxTitle) parsed.cashboxName = stripReserveCityFromCashbox(parsed.cashboxTitle);
      parsed.cashboxCombo = formatReserveCashboxCombo(parsed);
      return parsed;
    }

    function mergeReserveParsed(target, source, overwriteKeys) {
      if (!target || !source) return target;
      Object.keys(source).forEach(function(key) {
        if (key === "cashboxCombo") return;
        if (source[key] === null || source[key] === undefined || source[key] === "") return;
        if ((overwriteKeys || []).includes(key) || !target[key]) target[key] = source[key];
      });
      return target;
    }

    function parseReserveFromColumns(columns) {
      const parsed = emptyParsedReserve();
      parsed.amount = normalizeReserveAmount(columns[0]);
      const currencyInfo = parseReserveCurrency(columns[1]);
      parsed.currency = currencyInfo.currency;
      parsed.currencyCode = currencyInfo.currencyCode;
      parsed.transaction = columns[2] ? String(columns[2]).trim() : null;
      parsed.dateTime = normalizeReserveDateTime(columns[3]);
      parsed.caseCode = columns[4] ? String(columns[4]).trim().toUpperCase() : null;
      parsed.caseType = normalizeReserveCase(parsed.caseCode);
      const fgInfo = parseReserveFg(columns[6]);
      parsed.fg = fgInfo.number;
      parsed.fgName = fgInfo.name;
      parsed.cashboxNumber = columns[7] ? String(columns[7]).trim() : null;
      const cashboxInfo = splitReserveNameAndId(columns.slice(8).join(" "));
      parsed.cashboxTitle = cashboxInfo.title;
      parsed.cashboxName = cashboxInfo.name;
      parsed.id = cashboxInfo.id;
      return applyReserveKassaInfo(parsed);
    }

    function parseReserveLineFromText(text) {
      const source = String(text || "").replace(/\u00a0/g, " ");
      const tabLine = source.split(/\r?\n+/).find(function(line) {
        return line.split(/\t+/).filter(function(item) { return item.trim(); }).length >= 9;
      });
      if (tabLine) {
        const columns = tabLine.split(/\t+/).map(function(item) { return item.trim(); }).filter(Boolean);
        return parseReserveFromColumns(columns);
      }
      const main = source.match(/(^|\n)\s*(\d[\d\s]*(?:[,.]\d{1,2})?)\s+(.+?\([A-ZА-Я]{3,}[^)]*\))\s+(\d{6,})\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(П[12])\s+(.+?)(?=\n|$)/i);
      if (!main) return emptyParsedReserve();
      const parsed = emptyParsedReserve();
      parsed.amount = normalizeReserveAmount(main[2]);
      const currencyInfo = parseReserveCurrency(main[3]);
      parsed.currency = currencyInfo.currency;
      parsed.currencyCode = currencyInfo.currencyCode;
      parsed.transaction = main[4];
      parsed.dateTime = normalizeReserveDateTime(main[5]);
      parsed.caseCode = main[6].toUpperCase();
      parsed.caseType = normalizeReserveCase(parsed.caseCode);

      const tail = main[7].trim();
      const numericParts = Array.from(tail.matchAll(/\b\d{4,}\b/g));
      if (numericParts.length >= 2) {
        parsed.fg = parseReserveFgNumber(numericParts[0][0]);
        const fgStart = (numericParts[0].index || 0) + numericParts[0][0].length;
        const cashboxStart = numericParts[1].index || 0;
        parsed.fgName = tail.slice(fgStart, cashboxStart).trim() || null;
        parsed.cashboxNumber = numericParts[1][0];
        const cashboxTail = tail.slice(cashboxStart + numericParts[1][0].length).trim();
        const cashboxInfo = splitReserveNameAndId(cashboxTail);
        parsed.cashboxTitle = cashboxInfo.title;
        parsed.cashboxName = cashboxInfo.name;
        parsed.id = cashboxInfo.id;
      }
      return applyReserveKassaInfo(parsed);
    }

    function parseReserveU1(text) {
      const u1 = parseU1Ticket(text, new Date());
      const parsed = emptyParsedReserve();
      if (!u1) return parsed;

      parsed.id = u1.id;
      parsed.amount = normalizeReserveAmount(u1.amount);
      parsed.dateTime = u1.dateTime;
      parsed.caseType = u1.caseType;
      parsed.caseCode = u1.caseType === "Вывод" ? "П2" : "П1";
      parsed.currency = "Российский рубль";
      parsed.currencyCode = "RUB";

      if (isMbKassaRucashText(u1.agentSource || u1.agent)) {
        parsed.cashboxName = "Mbkassa Rucash";
        parsed.cashboxTitle = "Mbkassa Rucash";
        parsed.cashboxSourceTitle = "Mbkassa Rucash";
        parsed.cashboxCombo = "Mbkassa Rucash";
        parsed.dbCurrency = "RUB";
        return parsed;
      }

      const item = u1.agentItem || findReserveKassaInText(u1.agentSource || u1.agent) || findReserveKassaByName(u1.agentSource || u1.agent);
      if (item) {
        parsed.cashboxNumber = item.number || null;
        parsed.cashboxName = item.name || null;
        parsed.cashboxTitle = item.name || null;
        parsed.cashboxSourceTitle = u1.agentSource || item.name || null;
        parsed.fg = item.fg || null;
        parsed.dbCurrency = item.currency || null;
      } else {
        parsed.cashboxName = u1.agentSource || u1.agent || null;
        parsed.cashboxTitle = u1.agentSource || u1.agent || null;
        parsed.cashboxSourceTitle = u1.agentSource || u1.agent || null;
      }
      return applyReserveKassaInfo(parsed);
    }

    function parseReserveApplication(text) {
      const parsed = emptyParsedReserve();
      const source = normalizeStructuredParserText(text);
      const looksLikeApplication = /\[(?:ДЕПОЗИТ|ВЫВОД)\]|Deposit\s+ID|Withdrawal\s+ID|Номер\s+сч[её]та|Сумма\s+пополнения|Сумма\s+вывода/i.test(source);
      if (!looksLikeApplication) return parsed;
      const accountMatch = source.match(/Номер\s+сч[её]та\s*:\s*(\d{8,14})/i);
      if (accountMatch) parsed.id = accountMatch[1];
      const amountMatch = source.match(/Сумма\s+(?:пополнения|вывода)\s*:\s*([^\r\n]+)/i) || source.match(/^\s*Сумма\s*:\s*([^\r\n]+)/im);
      if (amountMatch) parsed.amount = normalizeReserveAmount(amountMatch[1]);
      const explicitCashbox = source.match(/^\s*(?:Касса|Название\s+кассы)\s*:\s*([^\r\n]+)/im);
      const methodRaw = getLabeledLineValue(source, "Метод\\s+оплаты");
      const methodName = cleanStructuredMethodName(methodRaw || "");
      let kassaItem = explicitCashbox ? (findReserveKassaByNumber(explicitCashbox[1]) || findReserveKassaByName(explicitCashbox[1])) : null;
      if (!kassaItem && methodRaw) {
        kassaItem = findKassaInText(methodRaw) || findReserveKassaByName(methodName) || findReserveKassaByName(methodRaw);
      }
      if (!kassaItem) kassaItem = findReserveKassaInText(source);
      if (kassaItem) {
        parsed.cashboxNumber = kassaItem.number || null;
        parsed.cashboxName = kassaItem.name || null;
        parsed.cashboxTitle = kassaItem.name || null;
        parsed.fg = kassaItem.fg || null;
        parsed.dbCurrency = kassaItem.currency || null;
      }
      return applyReserveKassaInfo(parsed);
    }

    function parseReserveExplicitPlayerId(text) {
      const lines = String(text || "").replace(/\u00a0/g, " ").split(/\r?\n+/);
      for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i].trim();
        if (!line) continue;
        let match = line.match(/^\s*Номер\s+сч[её]та\s*:\s*(\d{8,14})\b/i);
        if (match) return match[1];
        match = line.match(/^\s*(?:ID\s+игрока|Игрок|Номер\s+сч[её]та)\D{0,20}(\d{8,14})\b/i);
        if (match) return match[1];
        match = line.match(/^\s*ID\s+(\d{8,14})\b/i);
        if (match) return match[1];
        match = line.match(/^\s*(\d{8,14})\s*$/);
        if (match) return match[1];
      }
      return null;
    }

    function parseReserveReason(text) {
      const source = String(text || "").replace(/\u00a0/g, " ");
      const match = source.match(/^\s*Причина\s*[-:—]?\s*(.+)$/im);
      return match && match[1] ? match[1].trim() : RESERVE_DEFAULT_REASON;
    }

    function parseReserve(rawText) {
      const text = String(rawText || "");
      const parsed = emptyParsedReserve();
      parsed.reason = parseReserveReason(text);

      const u1Parsed = parseReserveU1(text);
      mergeReserveParsed(parsed, u1Parsed, ["id", "amount", "dateTime", "caseType", "caseCode", "cashboxNumber", "cashboxName", "cashboxTitle", "cashboxSourceTitle", "cashboxCombo", "fg", "fgName", "currency", "currencyCode", "dbCurrency"]);

      const lineParsed = parseReserveLineFromText(text);
      mergeReserveParsed(parsed, lineParsed);

      const appParsed = parseReserveApplication(text);
      mergeReserveParsed(parsed, appParsed, ["id"]);
      if (!parsed.amount && appParsed.amount) parsed.amount = appParsed.amount;

      if (!parsed.id) parsed.id = parseReserveExplicitPlayerId(text);
      applyReserveKassaInfo(parsed);
      if (!parsed.reason) parsed.reason = RESERVE_DEFAULT_REASON;
      return parsed;
    }

    function reserveFallback(value, label) {
      return value ? value : label + ": " + UNKNOWN;
    }

    function reserveCompact(value) {
      return value ? value : "-------";
    }

    function getLastDigit(value) {
      const digits = String(value || "").replace(/\D/g, "");
      return digits ? Number(digits.slice(-1)) : 0;
    }

    function getSecondLastDigit(value) {
      const digits = String(value || "").replace(/\D/g, "");
      return digits.length >= 2 ? Number(digits.slice(-2, -1)) : 0;
    }

    function getReserveGreeting(id) {
      const digit = getLastDigit(id);
      if ([1, 2, 3, 4].includes(digit)) return "Здравствуйте";
      if ([5, 6, 7, 8].includes(digit)) return "Добрый день";
      return "Приветствую";
    }

    function getReserveQuestion(id) {
      const digit = getSecondLastDigit(id);
      if ([1, 2, 3].includes(digit)) return "Можем ли";
      if ([4, 5, 6].includes(digit)) return "Можем";
      if ([7, 8].includes(digit)) return "Сможем";
      return "Нужно";
    }

    function getReserveAmountInteger(parsed) {
      return String(parsed && parsed.amount ? parsed.amount : "")
        .replace(/\u00a0/g, " ")
        .split(/[,.]/)[0]
        .replace(/\D/g, "");
    }

    function getReserveCurrencyWord(parsed) {
      const numberText = getReserveAmountInteger(parsed);
      const lastTwo = Number(numberText.slice(-2));
      const last = Number(numberText.slice(-1));
      if (lastTwo >= 11 && lastTwo <= 14) return "рублей";
      if (last === 1) return "рубль";
      if ([2, 3, 4].includes(last)) return "рубля";
      return "рублей";
    }

    function getReserveEffectiveCurrency(parsed) {
      return String(parsed && (parsed.currencyCode || parsed.dbCurrency || parsed.currency) || "").trim();
    }

    function getReserveAmountWithCurrency(parsed) {
      const amount = getReserveAmountInteger(parsed);
      if (!amount) return "-------";
      const currency = getReserveEffectiveCurrency(parsed).toUpperCase();
      if (!currency || currency === "RUB" || /^РУБ/.test(currency)) return amount + " руб";
      if (currency === "UZS" || /^СУМ/.test(currency)) return amount + " сум";
      if (currency === "KGS" || /^СОМ/.test(currency)) return amount + " сом";
      return amount + " " + currency;
    }

    function getReserveAmountText(parsed) {
      return getReserveAmountWithCurrency(parsed);
    }

    function getReserveTitleAmount(parsed) {
      return getReserveAmountWithCurrency(parsed);
    }

    function formatReserveWriteOffDate(date) {
      const source = date ? new Date(date.getTime()) : new Date();
      source.setDate(source.getDate() + 14);
      return pad2(source.getDate()) + "." + pad2(source.getMonth() + 1);
    }

    function formatReserveTransactionLine(parsed) {
      if (!parsed || !parsed.transaction) return "";
      return [parsed.transaction, parsed.dateTime, getReserveAmountWithCurrency(parsed)].filter(Boolean).join(" — ");
    }


    function getReserveSecurityAmountText(parsed) {
      const amount = getReserveAmountInteger(parsed);
      if (!amount) return "-------";
      const currency = getReserveEffectiveCurrency(parsed).toUpperCase();
      if (!currency || currency === "RUB" || /^РУБ/.test(currency)) return amount + " " + getReserveCurrencyWord(parsed);
      if (currency === "UZS" || /^СУМ/.test(currency)) return amount + " сум";
      if (currency === "KGS" || /^СОМ/.test(currency)) return amount + " сом";
      return amount + " " + currency;
    }

    function getReserveSecurityCashboxText(parsed) {
      const title = parsed && (parsed.cashboxSourceTitle || parsed.cashboxTitle || parsed.cashboxName) || "";
      const cleanTitle = reserveCompact(title);
      if (parsed && parsed.cashboxNumber && cleanTitle !== "-------") return parsed.cashboxNumber + " " + cleanTitle;
      return reserveCompact(parsed && (parsed.cashboxNumber || title));
    }

    function formatReserveSecurityReason(value) {
      const reason = reserveCompact(value || RESERVE_DEFAULT_REASON);
      return reason.replace(/^([А-ЯЁA-Z])/, function(match) { return match.toLowerCase(); });
    }

    function getReserveAgentPrefix(parsed) {
      if (parsed && parsed.cashboxNumber) {
        const item = findReserveKassaByNumber(parsed.cashboxNumber);
        if (item && item.type) return String(item.type).trim().toUpperCase();
      }
      return getAgentPrefix(parsed && (parsed.cashboxName || parsed.cashboxTitle));
    }

    function formatReserveTicketTitle(parsed) {
      return formatReserveTitle(parsed);
    }

    function formatReserveTicket(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка: Резерв невозможно поставить по выводам";
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      const blocks = [];
      blocks.push(reserveCompact(parsed.id));
      const transactionLine = formatReserveTransactionLine(parsed);
      if (transactionLine) blocks.push(transactionLine);
      const combo = parsed.cashboxCombo || formatReserveCashboxCombo(parsed) || parsed.cashboxName || parsed.cashboxTitle || "";
      if (combo) blocks.push(reserveCompact(combo));
      blocks.push(reserveCompact(parsed.reason || RESERVE_DEFAULT_REASON));
      return blocks.join("\n\n");
    }

    function formatReserveLineDateTime(value) {
      const source = reserveCompact(value);
      if (source === "-------") return withFallback(null, "Дата время");
      return source.replace(/^(\d{2}\.\d{2})\.\d{2,4}(\s+\d{1,2}:\d{2})$/, "$1$2");
    }

    function formatReserveTicketStyleLine(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка: Резерв невозможно поставить по выводам";
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      const combo = parsed.cashboxCombo || formatReserveCashboxCombo(parsed) || parsed.cashboxName || parsed.cashboxTitle || "";
      return [
        reserveCompact(parsed.id),
        formatReserveLineDateTime(parsed.dateTime),
        getReserveAmountInteger(parsed) || reserveCompact(parsed.amount),
        "[Резерв]",
        reserveCompact(combo)
      ].join(" ");
    }

    function formatReserveTicketLine(parsed) {
      return formatReserveTicketStyleLine(parsed);
    }

    function formatReserveUseradminTitle(parsed) {
      return formatReserveTitle(parsed);
    }

    function getReserveUseradminCurrency(parsed) {
      const raw = String(parsed.currencyCode || parsed.currency || "RUB").trim();
      if (!raw || /^руб/i.test(raw)) return "RUB";
      if (/^сум/i.test(raw)) return "UZS";
      if (/^сом/i.test(raw)) return "KGS";
      return raw.toUpperCase();
    }

    function getReserveUseradminAmountCurrency(parsed) {
      return [reserveCompact(parsed.amount), getReserveUseradminCurrency(parsed)].filter(Boolean).join(" ");
    }

    function formatReserveUseradmin(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка: Резерв невозможно поставить по выводам";
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      const lines = [
        "Необходимо списать резерв",
        "Cash desk: " + reserveCompact(parsed.cashboxName || parsed.cashboxTitle || ""),
        "Cash ID: " + reserveCompact(parsed.cashboxNumber || ""),
        "FG Name: " + reserveCompact(parsed.fgName || ""),
        "FG Number: " + reserveCompact(parsed.fg || ""),
        "Date, time : " + reserveCompact(parsed.dateTime),
        "Amount, currency: " + getReserveUseradminAmountCurrency(parsed),
        "Player's ID: " + reserveCompact(parsed.id),
        "transaction ID : " + reserveCompact(parsed.transaction),
        "The Security Team confirmed that I can process the return.",
        "Reason: " + reserveCompact(parsed.reason || RESERVE_DEFAULT_REASON)
      ];
      return lines.join("\n");
    }

    function formatReserveUseradminLine(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка: Резерв невозможно поставить по выводам";
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      return formatReserveUseradmin(parsed).replace(/\n/g, " | ");
    }

    function formatReserveTitleByMode(parsed) {
      return formatReserveTitle(parsed);
    }

    function formatReserveByMode(parsed) {
      if (reserveOutputMode === "ticket") return formatReserveTicket(parsed);
      if (reserveOutputMode === "useradmin") return formatReserveUseradmin(parsed);
      return formatReserve(parsed);
    }

    function formatReserveLineByMode(parsed) {
      return formatReserveTicketStyleLine(parsed);
    }

    function formatReserveTitle(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка";
      if (getReserveMissingPrompt(parsed)) return "Заголовок...";
      return [
        formatReserveWriteOffDate(new Date()),
        "[Резерв]",
        reserveCompact(parsed.cashboxTitle || parsed.cashboxName || parsed.cashboxNumber),
        getReserveTitleAmount(parsed)
      ].join(" ");
    }

    function formatReserve(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") {
        return "Ошибка: Резерв невозможно поставить по выводам";
      }
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      const cashboxText = getReserveSecurityCashboxText(parsed);
      const fgPart = parsed.fg ? "\nФГ " + parsed.fg : "";
      return "Здравствуйте! Можем ли поставить резерв на сумму "
        + getReserveSecurityAmountText(parsed)
        + " у игрока " + reserveCompact(parsed.id)
        + " по транзакции " + reserveCompact(parsed.transaction)
        + " от " + reserveCompact(parsed.dateTime)
        + " в пользу кассы " + cashboxText
        + fgPart + "?"
        + "\nПричина — " + formatReserveSecurityReason(parsed.reason || RESERVE_DEFAULT_REASON);
    }

    function formatReserveLine(parsed) {
      if (parsed.caseCode === "П2" || parsed.caseType === "Вывод") return "Ошибка: Резерв невозможно поставить по выводам";
      const missingPrompt = getReserveMissingPrompt(parsed);
      if (missingPrompt) return missingPrompt;
      return formatReserve(parsed).replace(/\n/g, " ");
    }

    function renderReserveFields(parsed) {
      if (!reserveFieldsView) return;
      const visibleFields = reserveFieldOrder;
      reserveFieldsView.innerHTML = "";
      visibleFields.forEach(function(key) {
        const field = document.createElement("div");
        const isFound = Boolean(parsed[key]);
        field.className = "field " + (isFound ? "found copyable" : "missing");
        if (isFound) {
          field.setAttribute("role", "button");
          field.setAttribute("tabindex", "0");
          field.setAttribute("title", "Кликните, чтобы скопировать поле");
        }

        const head = document.createElement("div");
        head.className = "field-head";

        const label = document.createElement("b");
        label.textContent = RESERVE_FIELD_LABELS[key] || key;

        const editButton = document.createElement("button");
        editButton.className = "edit-field";
        editButton.type = "button";
        editButton.textContent = currentReserveEditingField === key ? "Отмена" : "Редактировать";
        editButton.addEventListener("click", function(event) {
          event.stopPropagation();
          currentReserveEditingField = currentReserveEditingField === key ? null : key;
          renderReserveFields(parsed);
        });

        head.appendChild(label);
        head.appendChild(editButton);
        field.appendChild(head);

        if (currentReserveEditingField === key) {
          const editor = document.createElement("div");
          editor.className = "field-editor";

          const input = document.createElement("input");
          input.value = parsed[key] || "";
          input.placeholder = UNKNOWN;

          function applyReserveValue() {
            parsed[key] = input.value.trim() || null;
            updateReserveDirection();
            if (reserveTitleOutput) reserveTitleOutput.textContent = formatReserveTitleByMode(parsed);
            if (reserveOutput) reserveOutput.textContent = formatReserveByMode(parsed);
            if (reserveLineOutput) reserveLineOutput.textContent = formatReserveLineByMode(parsed);
          }
          input.addEventListener("input", applyReserveValue);
          input.addEventListener("click", function(event) {
            event.stopPropagation();
          });
          input.addEventListener("keydown", function(event) {
            if (event.key === "Enter") {
              event.preventDefault();
              currentReserveEditingField = null;
              renderReserveFields(parsed);
            }
            if (event.key === "Escape") {
              event.preventDefault();
              currentReserveEditingField = null;
              renderReserveFields(parsed);
            }
          });

          editor.appendChild(input);
          field.appendChild(editor);
          window.setTimeout(function() {
            input.focus();
            input.select();
          }, 0);
        } else {
          const value = document.createElement("span");
          value.textContent = parsed[key] || UNKNOWN;
          field.appendChild(value);
        }

        if (isFound && currentReserveEditingField !== key) {
          field.addEventListener("click", function() { copyText(parsed[key]); });
          field.addEventListener("keydown", function(event) {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              copyText(parsed[key]);
            }
          });
        }
        reserveFieldsView.appendChild(field);
      });
      if (reserveFieldSummary) reserveFieldSummary.textContent = "";
    }

    function renderReserveFromState() {
      updateReserveDirection();
      updateReserveOutputModeSwitch();
      if (reserveTitleOutput) reserveTitleOutput.textContent = formatReserveTitleByMode(currentReserveParsed);
      if (reserveOutput) reserveOutput.textContent = formatReserveByMode(currentReserveParsed);
      if (reserveLineOutput) reserveLineOutput.textContent = formatReserveLineByMode(currentReserveParsed);
      renderReserveFields(currentReserveParsed);
    }

    function transformReserve() {
      currentReserveParsed = parseReserve(reserveInputText ? reserveInputText.value : "");
      if (reservePlayerIdExtra && reservePlayerIdExtra.value.trim()) currentReserveParsed.id = reservePlayerIdExtra.value.trim();
      currentReserveEditingField = null;
      renderReserveFromState();
      hideToast();
    }

    function transformReserveDebounced() {
      window.clearTimeout(reserveTransformTimer);
      reserveTransformTimer = window.setTimeout(transformReserve, 120);
    }

    function renderFields(parsed) {
      /* Дополнительные поля оставлены в коде, но скрыты из деталей.
      const hasExtraInfo = extraFieldOrder.some(function(key) {
        return Boolean(parsed[key]);
      });
      const visibleFields = hasExtraInfo
        ? mainFieldOrder.concat(extraFieldOrder.filter(function(key) {
          return Boolean(parsed[key]);
        }), ["geo"])
        : mainFieldOrder;
      */
      const visibleFields = mainFieldOrder;
      const foundCount = visibleFields.filter(function(key) {
        return Boolean(parsed[key]);
      }).length;

      fieldsView.innerHTML = "";
      visibleFields.forEach(function(key) {
        const field = document.createElement("div");
        const isFound = Boolean(parsed[key]);
        field.className = "field " + (isFound ? "found copyable" : "missing");
        if (isFound) {
          field.setAttribute("role", "button");
          field.setAttribute("tabindex", "0");
          field.setAttribute("title", "Кликните, чтобы скопировать поле");
        }

        const head = document.createElement("div");
        head.className = "field-head";

        const label = document.createElement("b");
        label.textContent = FIELD_LABELS[key];

        const editButton = document.createElement("button");
        editButton.className = "edit-field";
        editButton.type = "button";
        editButton.textContent = currentEditingField === key ? "Отмена" : "Редактировать";
        editButton.addEventListener("click", function(event) {
          event.stopPropagation();
          currentEditingField = currentEditingField === key ? null : key;
          renderFields(parsed);
        });

        head.appendChild(label);
        head.appendChild(editButton);
        field.appendChild(head);

        if (currentEditingField === key) {
          const editor = document.createElement("div");
          editor.className = "field-editor";

          const input = document.createElement("input");
          input.value = parsed[key] || "";
          input.placeholder = UNKNOWN;

          function applyTicketValue() {
            parsed[key] = input.value.trim() || null;
            updateTicketDirectionFromParsed();
            ticketTitleOutput.textContent = TicketFormatter.formatTicketTitle(parsed, directionSelect ? directionSelect.value : null);
            ticketOutput.textContent = TicketFormatter.formatTicket(parsed);
            ticketLineOutput.textContent = TicketFormatter.formatTicketLine(parsed);
          }
          input.addEventListener("input", applyTicketValue);
          input.addEventListener("click", function(event) {
            event.stopPropagation();
          });
          input.addEventListener("keydown", function(event) {
            if (event.key === "Enter") {
              event.preventDefault();
              currentEditingField = null;
              renderFields(parsed);
            }
            if (event.key === "Escape") {
              event.preventDefault();
              currentEditingField = null;
              renderFields(parsed);
            }
          });

          editor.appendChild(input);
          field.appendChild(editor);
          window.setTimeout(function() {
            input.focus();
            input.select();
          }, 0);
        } else {
          const value = document.createElement("span");
          value.textContent = parsed[key] || UNKNOWN;
          field.appendChild(value);
        }

        if (isFound && currentEditingField !== key) {
          field.addEventListener("click", function() {
            copyText(parsed[key]);
          });
          field.addEventListener("keydown", function(event) {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              copyText(parsed[key]);
            }
          });
        }
        fieldsView.appendChild(field);
      });

      fieldSummary.textContent = "";
    }

    function renderTicketFromState() {
      updateTicketDirectionFromParsed();
      ticketTitleOutput.textContent = TicketFormatter.formatTicketTitle(currentParsed, directionSelect ? directionSelect.value : null);
      ticketOutput.textContent = TicketFormatter.formatTicket(currentParsed);
      ticketLineOutput.textContent = TicketFormatter.formatTicketLine(currentParsed);
      renderFields(currentParsed);
    }

    function transform() {
      currentParsed = ParserCore.parseTicket(inputText.value);
      currentEditingField = null;
      renderTicketFromState();
      hideToast();
    }

    function transformDebounced() {
      window.clearTimeout(autoTransformTimer);
      autoTransformTimer = window.setTimeout(transform, 120);
    }

    async function copyText(text) {
      const value = String(text || "");
      if (!value.trim()) {
        return;
      }

      try {
        if (!copyTextWithSelection(value) && navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(value);
        }
        showToast("Скопировано", 700);
      } catch (error) {
        showToast("Не удалось скопировать", 700);
      }
    }

    function copyTextWithSelection(text) {
      const temp = document.createElement("textarea");
      temp.value = text;
      temp.setAttribute("readonly", "");
      temp.style.position = "fixed";
      temp.style.left = "-9999px";
      document.body.appendChild(temp);
      temp.select();

      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch (error) {
        copied = false;
      }

      document.body.removeChild(temp);
      return copied;
    }

    function copyTicket() {
      copyText(ticketOutput.textContent || "");
    }

    function copyTicketTitle() {
      copyText(ticketTitleOutput.textContent || "");
    }

    function copyTicketLine() {
      copyText(ticketLineOutput.textContent || "");
    }

    function buildYouTrackIssueUrl(title, body, executor, direction, outputMode) {
      const cleanDirection = String(direction || "").trim();
      const baseUrl = YOUTRACK_DIRECTION_URLS[cleanDirection] || YOUTRACK_DIRECTION_URLS.Rucash;
      const url = new URL(baseUrl);
      url.searchParams.set("summary", title);
      url.searchParams.set("description", "\\" + body);
      appendYouTrackAssignee(url, executor);
      return url;
    }

    const RESERVE_YOUTRACK_TEMPLATE_URL = "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-reserv-&description=%5C-body-reserv-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+%D0%A1%D0%91&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81";

    function buildReserveYouTrackIssueUrl(title, body, executor) {
      const url = new URL(RESERVE_YOUTRACK_TEMPLATE_URL);
      url.searchParams.set("summary", title);
      url.searchParams.set("description", "\\" + body);
      appendYouTrackAssignee(url, executor);
      return url;
    }

    function pulseParserButton(button) {
      if (!button) return;
      button.classList.add("yt-colorized");
      window.setTimeout(function() {
        button.classList.remove("yt-colorized");
      }, 700);
    }

    let mbKassaRucashConfirmKey = null;

    function requireMbKassaRucashSecondAttempt(parsed, sourceText, kind) {
      const cashText = kind === "reserve"
        ? [parsed && parsed.cashboxName, parsed && parsed.cashboxTitle, parsed && parsed.cashboxSourceTitle, parsed && parsed.cashboxCombo].filter(Boolean).join(" ")
        : [parsed && parsed.agent, parsed && parsed.agentSource].filter(Boolean).join(" ");
      if (!isMbKassaRucashText(cashText)) return false;
      const key = kind + "|" + String(sourceText || "").trim() + "|" + cashText;
      if (mbKassaRucashConfirmKey !== key) {
        mbKassaRucashConfirmKey = key;
        showToast("Укажите корректную кассу", 1400);
        return true;
      }
      mbKassaRucashConfirmKey = null;
      return false;
    }

    function openYouTrackParser() {
      const missingPrompt = getTicketMissingPrompt(currentParsed);
      if (missingPrompt) {
        showToast(missingPrompt, 1200);
        return;
      }
      if (requireMbKassaRucashSecondAttempt(currentParsed, inputText ? inputText.value : "", "ticket")) return;
      pulseParserButton(youTrackParserBtn);
      showToast("ручная автоматизация", 1200);
      const title = (ticketTitleOutput.textContent || "").trim();
      const body = (ticketOutput.textContent || "").trim();

      if (!title || !body || title === "Заголовок..." || body.startsWith("Введите ")) {
        return;
      }

      try {
        const executor = executorSelect ? executorSelect.value : "Mr. Nobody";
        const direction = directionSelect ? directionSelect.value : getDirectionByAgent(currentParsed && currentParsed.agent);
        const url = buildYouTrackIssueUrl(title, body, executor, direction, "Тикет");
        window.open(url.toString(), "_blank", "noopener");
      } catch (error) {
        showToast("Не удалось открыть YouTrack", 1200);
      }
    }

    function openReserveYouTrackParser() {
      if (currentReserveParsed.caseCode === "П2" || currentReserveParsed.caseType === "Вывод") {
        showToast("Резерв невозможно поставить по выводам", 1200);
        return;
      }
      const missingPrompt = getReserveMissingPrompt(currentReserveParsed);
      if (missingPrompt) {
        showToast(missingPrompt, 1200);
        return;
      }
      if (requireMbKassaRucashSecondAttempt(currentReserveParsed, reserveInputText ? reserveInputText.value : "", "reserve")) return;
      pulseParserButton(reserveYouTrackParserBtn);
      const title = formatReserveTitle(currentReserveParsed).trim();
      const body = formatReserveTicket(currentReserveParsed).trim();

      if (!title || !body || title === "Заголовок..." || body.startsWith("Введите ")) {
        return;
      }

      try {
        const executor = reserveExecutorSelect ? reserveExecutorSelect.value : "Mr. Nobody";
        const url = buildReserveYouTrackIssueUrl(title, body, executor);
        window.open(url.toString(), "_blank", "noopener");
      } catch (error) {
        showToast("Не удалось открыть YouTrack", 1200);
      }
    }

    let toastTimer = null;

    function showToast(message, duration, className) {
      copyStatus.textContent = message;
      copyStatus.className = "toast";
      if (className) copyStatus.classList.add(className);
      copyStatus.classList.add("show");
      window.clearTimeout(toastTimer);
      toastTimer = window.setTimeout(hideToast, duration || 700);
    }

    function hideToast() {
      window.clearTimeout(toastTimer);
      copyStatus.className = "toast";
    }

    const RETENTION_FS_AMOUNT_MAP = Object.freeze({ "375": "480", "1125": "1280", "1875": "1920", "3750": "4200", "3875": "4200", "7500": "7500" });
    const RETENTION_FREEBET_YT_URL = "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-2&description=-body2-&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+Retention&c=%D0%92%D0%B8%D0%B4+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%BF%D0%BE+Retention+%D0%A4%D1%80%D0%B8%D0%B1%D0%B5%D1%82%D1%8B&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81";
    const RETENTION_FREESPIN_YT_URL = "https://youtrack.office.lan/newIssue?project=M1M&summary=-title-2&description=-body2-&c=relates+to+RGC-674&c=%D0%BE%D1%82%D0%BE%D0%B1%D1%80%D0%B0%D0%B6%D0%B0%D0%B5%D1%82%D1%81%D1%8F+%D0%B4%D0%BB%D1%8F+Mobcash+%281X%2FMB%29+Team&c=%D0%B4%D0%BE%D0%B1%D0%B0%D0%B2%D0%B8%D1%82%D1%8C+%D0%94%D0%BE%D1%81%D0%BA%D0%B0+Support+Mobcash&c=%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82+Mobcash+Support+Mobcash&c=%D0%9D%D0%B0%D0%BF%D1%80%D0%B0%D0%B2%D0%BB%D0%B5%D0%BD%D0%B8%D0%B5+%D0%BE%D0%B1%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D0%BA%D0%B8+Retention&c=%D0%92%D0%B8%D0%B4+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%BF%D0%BE+Retention+%D0%A4%D1%80%D0%B8%D1%81%D0%BF%D0%B8%D0%BD%D1%8B&c=%D0%A1%D1%82%D0%B0%D1%82%D1%83%D1%81+%D0%B7%D0%B0%D0%B4%D0%B0%D1%87%D0%B8+%D0%9D%D0%BE%D0%B2%D1%8B%D0%B9+%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81";

    function normalizeRetentionNumber(value) {
      const raw = String(value || "").replace(/[\s\u00a0]/g, "").replace(/[^\d.,]/g, "");
      if (!raw) return "";
      // Do not concatenate decimal digits with the integer amount.
      return raw.replace(/[,.]\d{1,2}$/, "").replace(/[^\d]/g, "");
    }

    function parseRetentionText(text) {
      const source = normalizeStructuredParserText(String(text || "").replace(/\r/g, ""));
      const isReferralFormat = /Заявка\s+на\s+выдачу\s+реферальной\s+награды/i.test(source);
      const isFilecheckFormat = !isReferralFormat
        && /MelID\s*:/i.test(source)
        && /TGID\s*:/i.test(source)
        && /Успешных\s+депозитов\s*:/i.test(source)
        && /Касса\s*:/i.test(source)
        && /Заявка\s*:/i.test(source)
        && /Сумма\s*:/i.test(source)
        && /Причина\s*:/i.test(source);
      const isDepositFormat = !isFilecheckFormat && (
        /\[\s*ДЕПОЗИТ/i.test(source)
        || /Deposit\s+ID\s*:/i.test(source)
        || /Сумма\s+пополнения\s*:/i.test(source)
      );

      if (isFilecheckFormat) {
        const idMatch = source.match(/^\s*(?:\*{0,2})MelID(?:\*{0,2})\s*:\s*[`*]*\s*(\d{5,})/im);
        const requestMatch = source.match(/^\s*(?:\*{0,2})Заявка(?:\*{0,2})\s*:\s*(?:\[(\d+)\]|(\d+))/im);
        const amountMatch = source.match(/^\s*(?:\*{0,2})Сумма(?:\*{0,2})\s*:\s*([\d\s\u00a0.,]+)/im);
        const reasonMatch = source.match(/^\s*(?:\*{0,2})Причина(?:\*{0,2})\s*:\s*(.+)$/im);
        const fsCountMatch = source.match(/(?:FS|фриспин(?:ов|ы)?)\s*[:=]?\s*(\d+)/i);
        return {
          requestNumber: requestMatch ? (requestMatch[1] || requestMatch[2]) : "",
          melbetId: idMatch ? idMatch[1] : "",
          idFormat: idMatch ? "MelID:" : "",
          bonus: amountMatch ? normalizeRetentionNumber(amountMatch[1]) : "",
          fsCount: fsCountMatch ? fsCountMatch[1] : "10",
          reason: reasonMatch ? reasonMatch[1].trim() : "",
          sourceType: "filecheck",
          legacy: false
        };
      }

      if (isDepositFormat) {
        const idMatch = source.match(/^\s*(?:\*{0,2})ID(?:\*{0,2})\s*:\s*(\d{5,})/im)
          || source.match(/Сумма\s+пополнения[\s\S]*?^\s*ID\s*:\s*(\d{5,})/im);
        const amountMatch = source.match(/^\s*(?:\*{0,2})Сумма\s+пополнения(?:\*{0,2})\s*:\s*([\d\s\u00a0.,]+)/im);
        const fsCountMatch = source.match(/(?:FS|фриспин(?:ов|ы)?)\s*[:=]?\s*(\d+)/i);
        const reasonMatch = source.match(/^\s*(?:Причина|Reason)\s*:\s*(.+)$/im);
        return {
          requestNumber: "",
          melbetId: idMatch ? idMatch[1] : "",
          idFormat: idMatch ? "ID:" : "",
          bonus: amountMatch ? normalizeRetentionNumber(amountMatch[1]) : "",
          fsCount: fsCountMatch ? fsCountMatch[1] : "10",
          reason: reasonMatch ? reasonMatch[1].trim() : "",
          sourceType: "deposit",
          legacy: false
        };
      }

      const requestMatch = source.match(/Заявка\s+на\s+выдачу\s+реферальной\s+награды\s*#\s*(\d+)/i) || source.match(/#\s*(\d+)/);
      const idMatch = source.match(/(?:Melbet\s*ID|MelID|ID)\s*:\s*[`*]*\s*(\d{5,})/i);
      const bonusMatch = source.match(/бонус\s*[`*]*\s*(\d[\d\s\u00a0]*)/i);
      const fsMatch = source.match(/(\d+)\s*фриспин/i);
      const reasonMatch = source.match(/^\s*(?:Причина|Reason)\s*:\s*(.+)$/im);
      const isFs = /фриспин/i.test(source);
      const isFreebet = /фрибет/i.test(source);
      return {
        requestNumber: requestMatch ? requestMatch[1] : "",
        melbetId: idMatch ? idMatch[1] : "",
        idFormat: idMatch ? ((source.match(/(Melbet\s*ID|MelID|ID)\s*:/i) || [])[1] || "") + ":" : "",
        bonus: bonusMatch ? normalizeRetentionNumber(bonusMatch[1]) : "",
        fsCount: fsMatch ? fsMatch[1] : "",
        reason: reasonMatch ? reasonMatch[1].trim() : "",
        sourceType: isFs ? "freespin" : (isFreebet ? "freebet" : "legacy"),
        legacy: true
      };
    }

    function formatRetentionDate(date) {
      return String(date.getDate()).padStart(2, "0") + "." + String(date.getMonth() + 1).padStart(2, "0");
    }

    function getRetentionLifeRange() {
      const from = new Date();
      from.setHours(0, 0, 0, 0);
      const to = new Date(from.getTime());
      to.setDate(to.getDate() + 7);
      return formatRetentionDate(from) + " до " + formatRetentionDate(to);
    }

    function getRetentionTitle() {
      return retentionKind === "freespin" ? "Запрос для:  Mobcash" : "Начисление фрибетов для: MobCash";
    }

    function getRetentionFsCount(parsed) {
      const mapped = RETENTION_FS_AMOUNT_MAP[parsed && parsed.bonus] || "";
      if (mapped === "4200") return "23";
      return (parsed && parsed.fsCount) || "15";
    }

    function roundRetentionAmount(value) {
      const n = Number(normalizeRetentionNumber(value));
      return Number.isFinite(n) && n > 0 ? Math.ceil(n / 50) * 50 : "Неизвестно";
    }

    function getRetentionBody(parsed) {
      const id = parsed.melbetId || "Неизвестно";
      const roundedAmount = parsed.sourceType === "deposit" ? roundRetentionAmount(parsed.bonus) : roundRetentionAmount(parsed.bonus);
      const reason = parsed.reason || "Прохождение реферальной программы";
      if (retentionKind === "freespin") {
        const fsCount = parsed.fsCount || getRetentionFsCount(parsed) || "15";
        const lifeRange = getRetentionLifeRange();
        const shortReason = /реферальн/i.test(reason) ? "Рефералка" : reason;
        return [
          id,
          "РФ",
          "RUB",
          (RETENTION_FS_AMOUNT_MAP[parsed.bonus] || parsed.bonus || "Неизвестно"),
          fsCount + " с вейджером 15",
          "Sweeet Bonanza 1000",
          "с даты создания в течение 7 дней в формате с " + lifeRange,
          reason,
          shortReason
        ].join("\n");
      }
      return [
        "РФ",
        roundedAmount,
        "RUB",
        "1",
        "без депа",
        "купон состоящий из трех событий, каждое из которых с коэффициентом не менее 1,4",
        "неделя",
        id,
        parsed.reason || "RUCASH Referal"
      ].join("\n");
    }

    function renderRetentionFields() {
      if (!retentionFieldsView) return;
      const mapped = currentRetentionParsed.sourceType === "deposit" ? roundRetentionAmount(currentRetentionParsed.bonus) : (RETENTION_FS_AMOUNT_MAP[currentRetentionParsed.bonus] || "");
      const rows = [
        ["Номер заявки", currentRetentionParsed.requestNumber],
        ["ID игрока", currentRetentionParsed.melbetId],
        ["Формат ID", currentRetentionParsed.idFormat || ""],
        ["Тип награды", retentionKind === "freespin" ? "Фриспин" : "Фрибет"],
        ["Бонус из заявки", currentRetentionParsed.bonus],
        [retentionKind === "freespin" ? "Сумма начисления" : "Сумма", retentionKind === "freespin" ? mapped : (currentRetentionParsed.sourceType === "deposit" ? roundRetentionAmount(currentRetentionParsed.bonus) : currentRetentionParsed.bonus)]
      ];
      if (retentionKind === "freespin") rows.push(["Количество FS", getRetentionFsCount(currentRetentionParsed)]);
      retentionFieldsView.innerHTML = "";
      rows.forEach(function(row) {
        const field = document.createElement("div");
        field.className = "field " + (row[1] ? "found copyable" : "missing");
        field.innerHTML = '<div class="field-head"><b></b></div><span></span>';
        field.querySelector("b").textContent = row[0];
        field.querySelector("span").textContent = row[1] || "Неизвестно";
        if (row[1]) field.addEventListener("click", function() { copyText(String(row[1])); });
        retentionFieldsView.appendChild(field);
      });
      if (retentionFieldSummary) retentionFieldSummary.textContent = currentRetentionParsed.melbetId && currentRetentionParsed.bonus ? "" : "Проверьте исходный текст";
    }

    function getRetentionLine(parsed) {
      const requestNumber = parsed.requestNumber || "";
      const id = parsed.melbetId || "Неизвестно";
      const type = retentionKind === "freespin" ? "FS" : "FB";
      const amount = parsed.sourceType === "deposit" ? roundRetentionAmount(parsed.bonus) : (retentionKind === "freespin"
        ? (RETENTION_FS_AMOUNT_MAP[parsed.bonus] || "Неизвестно")
        : (parsed.bonus || "Неизвестно"));
      const life = retentionKind === "freespin" ? getRetentionLifeRange() : "неделя";
      return parsed.sourceType === "deposit" ? [id, type, amount, life].join(" ") : [requestNumber, id, type, amount, life].filter(Boolean).join(" ");
    }

    function renderRetentionMarkdownPreview(target, rawText) {
      if (!target) return;
      const raw = String(rawText || "");
      target.dataset.copyText = raw;
      target.innerHTML = escapeHtml(raw)
        .replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*([^*\n]+?)\*/g, "<em>$1</em>");
    }

    function renderRetentionFromState(autoDetect) {
      if (autoDetect !== false) {
        currentRetentionParsed = parseRetentionText(retentionInputText ? retentionInputText.value : "");
        if (currentRetentionParsed.legacy) { retentionKind = currentRetentionParsed.sourceType === "freespin" ? "freespin" : "freebet"; }
      }
      if (retentionKindSwitch) {
        retentionKindSwitch.dataset.mode = retentionKind;
        retentionKindSwitch.setAttribute("aria-checked", retentionKind === "freespin" ? "true" : "false");
        retentionKindSwitch.disabled = !!currentRetentionParsed.legacy;
        retentionKindSwitch.style.opacity = currentRetentionParsed.legacy ? ".45" : "1";
        retentionKindSwitch.title = currentRetentionParsed.legacy ? "Старый формат — переключатель заблокирован" : "Выберите тип начисления";
      }
      if (retentionTitleOutput) retentionTitleOutput.textContent = getRetentionTitle();
      if (retentionOutput) renderRetentionMarkdownPreview(retentionOutput, getRetentionBody(currentRetentionParsed));
      if (retentionLineOutput) retentionLineOutput.textContent = getRetentionLine(currentRetentionParsed);
      renderRetentionFields();
      if (retentionInputText) localStorage.setItem(RETENTION_DRAFT_KEY, retentionInputText.value || "");
      try {
        localStorage.setItem("webL031RetentionSettings", JSON.stringify({kind: retentionKind}));
        if (!localStorage.getItem("webL031RetentionTemplates")) {
          localStorage.setItem("webL031RetentionTemplates", JSON.stringify({
            freebet: ["РФ", "{amount}", "RUB", "1", "без депа", "купон состоящий из трех событий, каждое из которых с коэффициентом не менее 1,4", "неделя", "{id}", "RUCASH Referal"].join("\n"),
            freespin: ["{id}", "РФ", "RUB", "{amount}", "15 с вейджером 15", "Sweeet Bonanza 1000", "с даты создания в течение 7 дней в формате с {dateRange}", "Прохождение реферальной программы", "Рефералка"].join("\n")
          }));
        }
      } catch (error) {}
    }

    function buildRetentionYouTrackIssueUrl() {
      const base = retentionKind === "freespin" ? RETENTION_FREESPIN_YT_URL : RETENTION_FREEBET_YT_URL;
      const url = new URL(base);
      url.searchParams.set("summary", getRetentionTitle());
      url.searchParams.set("description", getRetentionBody(currentRetentionParsed));
      return url;
    }

    function openRetentionYouTrackParser() {
      if (!currentRetentionParsed.melbetId) { showToast("Не найден Melbet ID", 1200); return; }
      if (!currentRetentionParsed.bonus) { showToast("Не найдена сумма бонуса", 1200); return; }
      if (retentionKind === "freespin" && currentRetentionParsed.legacy && !RETENTION_FS_AMOUNT_MAP[currentRetentionParsed.bonus]) {
        showToast("Нет суммы в таблице Retention", 1400);
        return;
      }
      pulseParserButton(retentionYouTrackParserBtn);
      try { window.open(buildRetentionYouTrackIssueUrl().toString(), "_blank", "noopener"); }
      catch (error) { showToast("Не удалось открыть YouTrack", 1200); }
    }

    function setRetentionUnlocked(value, withMessage) {
      retentionUnlocked = !!value;
      try { localStorage.setItem(RETENTION_UNLOCK_KEY, retentionUnlocked ? "1" : "0"); } catch (error) {}
      if (converterModeSwitch) {
        converterModeSwitch.classList.toggle("retention-enabled", retentionUnlocked);
        const retentionLabel = converterModeSwitch.querySelector('.converter-mode-label[data-mode="retention"]');
        if (retentionLabel) retentionLabel.textContent = retentionUnlocked ? "Retention" : "Retention 🔒";
        converterModeSwitch.title = retentionUnlocked ? "Режим преобразователя" : "Retention заблокирован. Разблокировка через консоль.";
      }
      if (!retentionUnlocked && converterMode === "retention") setConverterMode("tickets", false);
      if (withMessage) appendConsoleLine(retentionUnlocked ? "retention mode unlocked" : "retention mode locked");
    }

    function clearAll() {
      inputText.value = "";
      localStorage.removeItem(TICKET_DRAFT_KEY);
      ticketTitleOutput.textContent = "";
      ticketOutput.textContent = "";
      ticketLineOutput.textContent = "";
      hideToast();
      currentParsed = emptyParsedTicket();
      currentEditingField = null;
      renderFields(currentParsed);
      inputText.focus();
    }

    function updateSectionTitleTemplateState() {
      if (!sectionTitle) return;
      const isTemplates = activeView === "templates";
      sectionTitle.classList.toggle("template-root-link", isTemplates);
      sectionTitle.classList.toggle("active-template-root", isTemplates && currentTemplateFolder === null);
      if (isTemplates) {
        sectionTitle.setAttribute("role", "button");
        sectionTitle.setAttribute("tabindex", "0");
        sectionTitle.setAttribute("title", "Показать все шаблоны");
      } else {
        sectionTitle.removeAttribute("role");
        sectionTitle.removeAttribute("tabindex");
        sectionTitle.removeAttribute("title");
      }
    }

    function updateHeaderSwitchVisibility(view) {
      if (converterModeSwitch) converterModeSwitch.hidden = view !== "converter";
      if (templateModeSwitch) templateModeSwitch.hidden = view !== "templates";
      if (templateDownloadBtn) templateDownloadBtn.hidden = view !== "templates";
      if (kassaModeSwitch) kassaModeSwitch.hidden = view !== "kassa";
      updateKassaDbVersionBadge(view === "kassa");
      updateKassaUnsyncBadge();
      updateSectionTitleTemplateState();
      renderTemplateFolderBar();
    }

    function updateConverterModeVisibility(view) {
      updateHeaderSwitchVisibility(view);
    }

    function showConverterWorkbench(targetMode) {
      [ticketWorkbench, reserveWorkbench, retentionWorkbench].forEach(function(panel) {
        if (!panel) return;
        panel.hidden = true;
        panel.classList.remove("mode-fade-out", "mode-fade-in");
      });
      const nextPanel = targetMode === "reserves" ? reserveWorkbench : (targetMode === "retention" ? retentionWorkbench : ticketWorkbench);
      if (nextPanel) nextPanel.hidden = false;
    }

    function setConverterMode(mode, withToast) {
      let nextMode = mode === "reserves" ? "reserves" : (mode === "retention" && retentionUnlocked ? "retention" : "tickets");
      converterMode = nextMode;
      if (converterModeSwitch) {
        converterModeSwitch.classList.toggle("retention-enabled", retentionUnlocked);
        converterModeSwitch.dataset.mode = converterMode;
        converterModeSwitch.setAttribute("aria-checked", converterMode !== "tickets" ? "true" : "false");
        const label = converterMode === "reserves" ? "Резервы" : (converterMode === "retention" ? "Retention" : "Тикеты");
        converterModeSwitch.setAttribute("aria-label", "Режим: " + label);
      }
      showConverterWorkbench(converterMode);
      localStorage.setItem(CONVERTER_MODE_KEY, converterMode);
      if (converterMode === "reserves") renderReserveFromState();
      else if (converterMode === "retention") renderRetentionFromState();
      else renderTicketFromState();
    }

    function toggleConverterMode() {
      if (retentionUnlocked) {
        const order = ["tickets", "reserves", "retention"];
        const index = order.indexOf(converterMode);
        setConverterMode(order[(index + 1) % order.length], true);
      } else {
        setConverterMode(converterMode === "tickets" ? "reserves" : "tickets", true);
      }
    }

    function loadConverterMode() {
      setRetentionUnlocked(retentionUnlocked, false);
      const saved = localStorage.getItem(CONVERTER_MODE_KEY);
      setConverterMode(saved === "reserves" ? "reserves" : (saved === "retention" ? "retention" : "tickets"), false);
    }

    function getSettingsNavContainer(button) {
      if (!button) return null;
      return button.id === "navKassaCheckerBtn" ? (button.closest(".kassa-nav-wrap") || button) : button;
    }

    function isSettingsTabHidden(button) {
      return !!button && button.dataset.settingsHidden === "1";
    }

    function applySettingsTabVisibility() {
      SETTINGS_NAV_BUTTONS.forEach(function(button) {
        if (button.dataset.settingsHidden !== "1") button.dataset.settingsHidden = "0";
        const container = getSettingsNavContainer(button);
        if (container) container.classList.toggle("settings-tab-hidden", isSettingsTabHidden(button));
      });
    }

    function getViewButton(view) {
      if (view === "templates") return navTemplatesBtn;
      if (view === "converter") return navConverterBtn;
      if (view === "kassa") return navKassaCheckerBtn;
      if (view === "afterburner") return navAfterburnerBtn;
      return navKnowledgeBtn;
    }

    function getFirstEnabledSettingsView() {
      const order = ["knowledge", "converter", "templates", "kassa", "afterburner"];
      return order.find(function(view) {
        return !isSettingsTabHidden(getViewButton(view));
      }) || "knowledge";
    }

    function ensureVisibleActiveView() {
      if (settingsModeActive) return;
      const currentButton = getViewButton(activeView);
      if (!isSettingsTabHidden(currentButton)) return;
      applyViewSwitch(getFirstEnabledSettingsView());
    }

    function updateSettingsModeUi() {
      document.body.classList.toggle("settings-mode", settingsModeActive);
      document.body.dataset.settingsMode = settingsModeActive ? "1" : "0";
      document.body.dataset.settingsGearDisabled = settingsGearDisabled ? "1" : "0";

      if (settingsModeBtn) {
        settingsModeBtn.classList.toggle("active", settingsModeActive);
        settingsModeBtn.classList.toggle("settings-disabled", settingsGearDisabled);
        settingsModeBtn.setAttribute("aria-pressed", settingsModeActive ? "true" : "false");
        settingsModeBtn.setAttribute("aria-disabled", settingsGearDisabled ? "true" : "false");
        settingsModeBtn.title = settingsGearDisabled ? "Режим настройки отключён" : "Режим настройки";
      }

      if (settingsPanel && settingsModeActive) settingsPanel.open = true;
      if (settingsModeToast) settingsModeToast.hidden = !settingsModeActive;
      applySettingsTabVisibility();
    }

    function setSettingsMode(active, options) {
      const opts = options || {};
      if (active && opts.source === "gear" && settingsGearDisabled) return false;
      const next = !!active;
      const changed = settingsModeActive !== next;
      settingsModeActive = next;
      updateSettingsModeUi();
      if (!settingsModeActive) ensureVisibleActiveView();
      if (changed && !opts.silent) markKassaUnsynced();
      return true;
    }

    function toggleSettingsMode(source) {
      if (source === "gear" && settingsGearDisabled) return false;
      return setSettingsMode(!settingsModeActive, { source: source || "ui" });
    }

    function toggleSettingsTab(button) {
      if (!settingsModeActive || !button) return false;
      button.dataset.settingsHidden = isSettingsTabHidden(button) ? "0" : "1";
      applySettingsTabVisibility();
      markKassaUnsynced();
      return true;
    }

    function toggleSettingsGearDisabled() {
      settingsGearDisabled = !settingsGearDisabled;
      if (settingsGearDisabled && settingsModeActive) {
        settingsModeActive = false;
      }
      updateSettingsModeUi();
      if (!settingsModeActive) ensureVisibleActiveView();
      markKassaUnsynced();
      return settingsGearDisabled;
    }

    function initializeSettingsMode() {
      applySettingsTabVisibility();
      updateSettingsModeUi();
      if (!settingsModeActive && isSettingsTabHidden(getViewButton(activeView))) {
        activeView = getFirstEnabledSettingsView();
      }
    }

    function getViewTitle(view) {
      const titles = {
        converter: "Создать Тикет",
        templates: "Шаблоны",
        kassa: "Список касс",
        knowledge: "База данных",
        afterburner: "Afterburner"
      };
      return titles[view] || "Web L0 3.1";
    }

    function switchView(view) {
      if (view === activeView) return;
      const currentView = activeView === "templates"
        ? templatesView
        : activeView === "kassa"
          ? kassaCheckerView
          : activeView === "knowledge"
            ? knowledgeBaseView
            : activeView === "afterburner"
              ? afterburnerView
              : converterView;

      currentView.classList.add("view-fade");
      window.setTimeout(function() {
        applyViewSwitch(view);
      }, 50);
    }

    function applyViewSwitch(view) {
      const isConverter = view === "converter";
      const isTemplates = view === "templates";
      const isKassaChecker = view === "kassa";
      const isKnowledge = view === "knowledge";
      const isAfterburner = view === "afterburner";
      converterView.classList.toggle("hidden", !isConverter);
      templatesView.classList.toggle("hidden", !isTemplates);
      kassaCheckerView.classList.toggle("hidden", !isKassaChecker);
      knowledgeBaseView.classList.toggle("hidden", !isKnowledge);
      afterburnerView.classList.toggle("hidden", !isAfterburner);
      [converterView, templatesView, kassaCheckerView, knowledgeBaseView, afterburnerView].forEach(function(panel) {
        panel.classList.toggle("view-fade", false);
      });

      [navConverterBtn, navTemplatesBtn, navKassaCheckerBtn, navKnowledgeBtn, navAfterburnerBtn].forEach(function(button) {
        button.classList.remove("active", "primary");
      });
      const activeButton = isTemplates
        ? navTemplatesBtn
        : isKassaChecker
          ? navKassaCheckerBtn
          : isKnowledge
            ? navKnowledgeBtn
            : isAfterburner
              ? navAfterburnerBtn
              : navConverterBtn;
      activeButton.classList.add("active", "primary");
      activeView = view;
      sectionTitle.textContent = getViewTitle(view);
      updateConverterModeVisibility(view);
      updateCommandListButtonVisibility();
      updateTemplateExpandSlotVisibility();
    }

    function saveTicketDraft() {
      localStorage.setItem(TICKET_DRAFT_KEY, inputText.value);
    }

    function loadTicketDraft() {
      const saved = localStorage.getItem(TICKET_DRAFT_KEY);
      if (saved) {
        inputText.value = saved;
        transform();
      }
    }

    function loadExecutorChoice() {
      const saved = localStorage.getItem(EXECUTOR_KEY);
      if (saved && executorSelect && Array.from(executorSelect.options).some(function(option) { return option.value === saved; })) executorSelect.value = saved;
      const reserveSaved = localStorage.getItem(EXECUTOR_KEY + "Reserve");
      if (reserveSaved && reserveExecutorSelect && Array.from(reserveExecutorSelect.options).some(function(option) { return option.value === reserveSaved; })) reserveExecutorSelect.value = reserveSaved;
    }

    function saveExecutorChoice() {
      if (executorSelect) localStorage.setItem(EXECUTOR_KEY, executorSelect.value);
      if (reserveExecutorSelect) localStorage.setItem(EXECUTOR_KEY + "Reserve", reserveExecutorSelect.value);
    }

    function updateStandardTemplatesButton() {
      const hasInstalledStandards = Array.isArray(STANDARD_TEMPLATE_SOURCES) && STANDARD_TEMPLATE_SOURCES.length > 0;
      if (toggleDefaultTemplatesBtn) setIndicator(toggleDefaultTemplatesBtn, standardTemplatesEnabled);
      if (chooseDirBtn) {
        chooseDirBtn.textContent = standardTemplatesEnabled ? "Править" : "Загрузить файлы";
        chooseDirBtn.setAttribute("aria-expanded", templateEditMenu && !templateEditMenu.hidden ? "true" : "false");
      }
      if (restoreStandardTemplatesBtn) {
        restoreStandardTemplatesBtn.textContent = hasInstalledStandards ? "Очистить" : "Восстановить стандартные";
      }
      if (templateEditMenu && !standardTemplatesEnabled) templateEditMenu.hidden = true;
      if (templateModeSwitch) {
        templateModeSwitch.dataset.mode = standardTemplatesEnabled ? "standard" : "loading";
        templateModeSwitch.setAttribute("aria-checked", standardTemplatesEnabled ? "true" : "false");
        templateModeSwitch.setAttribute("aria-label", "Шаблоны: " + (standardTemplatesEnabled ? "Стандартные" : "Загрузка"));
      }
      renderTemplateFolderBar();
    }

    function updateCommandListButtonVisibility() {
      if (commandListBtn) commandListBtn.hidden = true;
    }

    function updateTemplateExpandSlotVisibility() {
      if (!templateExpandSlot) return;
      const visible = activeView === "templates";
      templateExpandSlot.classList.toggle("templates-active", visible);
      templateExpandSlot.setAttribute("aria-hidden", visible ? "false" : "true");
    }

    function closeTemplateEditMenu() {
      if (templateEditMenu) templateEditMenu.hidden = true;
      if (chooseDirBtn) chooseDirBtn.setAttribute("aria-expanded", "false");
    }

    function toggleTemplateEditMenu() {
      if (!templateEditMenu) return;
      templateEditMenu.hidden = !templateEditMenu.hidden;
      if (chooseDirBtn) chooseDirBtn.setAttribute("aria-expanded", templateEditMenu.hidden ? "false" : "true");
    }

    const EXTRA_COMMAND_LIST = [
      "/send_to_user TG_ID",
      "/ban TG_ID",
      "/unban TG_ID",
      "/get_balance"
    ];

    const COMMAND_LIST_META = Object.freeze({
      "/polygon_trigger": {
        label: "/polygon_trigger NUM VAULE",
        description: "Устанавливает триггер на классический полигон. Не работает с автополигоном."
      },
      "/polygon_status": {
        label: "/polygon_status",
        description: "Показывает текущий статус классического полигона."
      },
      "/polygon_stop": {
        label: "/polygon_stop",
        description: "Останавливает текущий классический полигон."
      },
      "/polygon_stop_all": {
        label: "/polygon_stop_all",
        description: "Останавливает все активные классические полигоны."
      },
      "/polygon_list": {
        label: "/polygon_list",
        description: "Показывает список полигонов."
      },
      "/send_to_user": {
        label: "/send_to_user TG_ID",
        description: "Если ответить этой командой на сообщение, отправляет это сообщение пользователю с указанным TG_ID."
      },
      "/ban": {
        label: "/ban TG_ID",
        description: "Блокирует пользователя с указанным TG_ID."
      },
      "/unban": {
        label: "/unban TG_ID",
        description: "Снимает блокировку с пользователя с указанным TG_ID."
      },
      "/get_balance": {
        label: "/get_balance",
        description: "Запрашивает текущий баланс."
      }
    });

    function normalizeCommandListEntry(command) {
      const source = String(command || "").trim();
      if (!source || source.charAt(0) !== "/") return null;
      const base = source.split(/\s+/)[0].toLowerCase();
      const meta = COMMAND_LIST_META[base] || null;
      return {
        key: base,
        label: meta ? meta.label : base,
        description: meta ? meta.description : ("Команда " + base)
      };
    }

    function getPolygonCommandLines() {
      const unique = new Map();
      const commandFolderRegex = /(plg|polygon|poligon).*команд|команд.*(plg|polygon|poligon)/i;
      const sources = cloneStandardTemplateSources(DEFAULT_STANDARD_TEMPLATE_SOURCES)
        .concat(cloneStandardTemplateSources(STANDARD_TEMPLATE_SOURCES));

      sources.forEach(function(source) {
        const folder = String(source && source.folder || "");
        const label = String(source && source.label || "");
        if (!commandFolderRegex.test(folder) && !commandFolderRegex.test(label)) return;
        String(source.text || "").split(/\n+/).forEach(function(line) {
          const entry = normalizeCommandListEntry(line);
          if (entry && !unique.has(entry.key)) unique.set(entry.key, entry);
        });
      });
      EXTRA_COMMAND_LIST.forEach(function(command) {
        const entry = normalizeCommandListEntry(command);
        if (entry && !unique.has(entry.key)) unique.set(entry.key, entry);
      });
      return Array.from(unique.values());
    }

    function openCommandListModal() {
      if (!commandListModal || !commandListBody) return;
      commandListBody.innerHTML = "";
      const commands = getPolygonCommandLines();
      if (!commands.length) {
        const empty = document.createElement("div");
        empty.className = "command-list-empty";
        empty.textContent = "Команды не найдены";
        commandListBody.appendChild(empty);
      } else {
        commands.forEach(function(command) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "command-copy-btn";
          button.textContent = command.label;
          button.title = command.description;
          button.setAttribute("aria-label", command.label + ". " + command.description);
          button.addEventListener("click", function() { copyText(command.label); });
          commandListBody.appendChild(button);
        });
      }
      commandListModal.hidden = false;
    }

    function setTemplateMode(mode, withToast) {
      standardTemplatesEnabled = mode === "standard";
      updateStandardTemplatesButton();
      if (standardTemplatesEnabled) {
        loadStandardTemplates();
        return;
      }
      if (standardTemplatesActive) {
        standardTemplatesActive = false;
      }
      templateFiles = loadedTemplateFiles.slice();
      currentTemplateIndex = 0;
      currentTemplateFolder = null;
      templateMenu.innerHTML = "";
      templateBoard.innerHTML = "";
      fallbackMsg.style.display = templateFiles.length ? "none" : "none";
      renderTemplateFolderBar();
      renderTemplateMenu();
      renderTemplateBoard();
    }

    function toggleTemplateMode() {
      setTemplateMode(standardTemplatesEnabled ? "loading" : "standard", true);
    }

    function loadStandardTemplates() {
      standardTemplatesActive = true;
      templateFiles = STANDARD_TEMPLATE_SOURCES.map(function(source) {
        const phrases = ensureTemplateTags(parseTemplateTxt(source.text)).filter(function(item) {
          return item.text;
        });
        return {
          label: source.label,
          folder: source.folder || source.label,
          phrases: phrases
        };
      }).filter(function(file) {
        return file.phrases.length;
      });
      currentTemplateIndex = 0;
      currentTemplateFolder = null;
      templateExpandAll = false;
      setIndicator(toggleTemplateExpandBtn, templateExpandAll);
      toggleTemplateExpandBtn.childNodes[0].nodeValue = "Развернуть шаблоны ";
      fallbackMsg.style.display = "none";
      renderTemplateFolderBar();
      renderTemplateMenu();
      renderTemplateBoard();
    }

    function serializeStandardTemplateSources() {
      return JSON.stringify(cloneStandardTemplateSources(STANDARD_TEMPLATE_SOURCES), null, 2).replace(/<\//g, "<\\/");
    }

    function buildStandardTemplateSourcesCodeBlock() {
      return [
        "// --------------НАЧАЛО СТАНДАРТНЫХ ШАБЛОНОВ ------------",
        "    let STANDARD_TEMPLATE_SOURCES = " + serializeStandardTemplateSources() + ";",
        "    // ------------КОНЕЦ СТАНДАРТНЫХ ШАБЛОНОВ---------------"
      ].join("\n");
    }

    function restoreDefaultStandardTemplates() {
      STANDARD_TEMPLATE_SOURCES = cloneStandardTemplateSources(DEFAULT_STANDARD_TEMPLATE_SOURCES);
      writeStandardTemplateCache();
      standardTemplatesEnabled = true;
      updateStandardTemplatesButton();
      loadStandardTemplates();
      markKassaUnsynced();
      showToast("Стандартные шаблоны восстановлены", 1200);
    }

    function deleteStandardTemplates() {
      STANDARD_TEMPLATE_SOURCES = [];
      writeStandardTemplateCache();
      standardTemplatesEnabled = true;
      standardTemplatesActive = true;
      updateStandardTemplatesButton();
      loadStandardTemplates();
      markKassaUnsynced();
      showToast("Стандартные шаблоны очищены", 1200);
    }

    async function installStandardTemplateFiles(files) {
      const nextSources = [];
      for (const file of files) {
        if (!/\.txt$/i.test(file.name)) continue;
        const text = await file.text();
        if (!String(text || "").trim()) continue;
        nextSources.push({
          label: templateLabelFromFile(file),
          folder: templateFolderFromFile(file),
          text: text
        });
      }
      templateInstallStandardMode = false;
      if (!nextSources.length) {
        showToast("Шаблоны не найдены", 1200);
        return;
      }
      STANDARD_TEMPLATE_SOURCES = nextSources;
      writeStandardTemplateCache();
      standardTemplatesEnabled = true;
      updateStandardTemplatesButton();
      templatesView.classList.add("templates-loading");
      templateMenu.innerHTML = "";
      templateBoard.innerHTML = "";
      animateTemplateLoadBar(function() {
        loadStandardTemplates();
        templatesView.classList.remove("templates-loading");
      });
      markKassaUnsynced();
      showToast("Стандартные шаблоны обновлены", 1200);
    }

    function parsePlainTemplateBlocks(text) {
      return String(text || "")
        .split(/\n\s*\n/g)
        .map(function(block) { return block.trim(); })
        .filter(Boolean)
        .map(function(block) {
          const lines = block.split(/\r?\n/).map(function(line) {
            return line.trim();
          }).filter(Boolean);
          let tag = null;
          if (lines[0] && lines[0].startsWith("[") && lines[0].includes("]")) {
            const match = lines[0].match(/^\[([^\]]+)\]/);
            if (match) tag = match[1].trim();
            lines.shift();
          }
          return { tag: tag, text: lines.join("\n").trim() };
        });
    }

    function getTemplateQuoteMeta(line) {
      const match = String(line || "").match(/^\s*(?:\[([^\]]+)\]\s*)?(["«“])(.*)$/);
      if (!match) return null;
      const opener = match[2];
      return {
        tag: match[1] ? match[1].trim() : null,
        opener: opener,
        closer: opener === "«" ? "»" : opener === "“" ? "”" : "\"",
        rest: match[3] || ""
      };
    }

    function readQuotedTemplateBlock(lines, startIndex, externalTag) {
      const meta = getTemplateQuoteMeta(lines[startIndex]);
      if (!meta) return null;

      const closer = meta.closer;
      const contentLines = [];
      let endIndex = -1;

      function takeClosing(line) {
        const rightTrimmed = String(line || "").replace(/\s+$/g, "");
        if (!rightTrimmed.endsWith(closer)) return null;
        return rightTrimmed.slice(0, -closer.length);
      }

      const firstClosed = takeClosing(meta.rest);
      if (firstClosed !== null) {
        contentLines.push(firstClosed);
        endIndex = startIndex;
      } else {
        contentLines.push(meta.rest);
        for (let index = startIndex + 1; index < lines.length; index += 1) {
          const closed = takeClosing(lines[index]);
          if (closed !== null) {
            contentLines.push(closed);
            endIndex = index;
            break;
          }
          contentLines.push(lines[index]);
        }
      }

      if (endIndex === -1) return null;

      let content = contentLines.join("\n").trim();
      let innerTag = null;
      const innerMatch = content.match(/^\s*\[([^\]]+)\]\s*/);
      if (innerMatch) {
        innerTag = innerMatch[1].trim();
        content = content.slice(innerMatch[0].length).trim();
      }

      return {
        endIndex: endIndex,
        entry: {
          tag: externalTag || meta.tag || innerTag || null,
          text: content
        }
      };
    }

    function parseTemplateTxt(text) {
      const source = String(text || "").replace(/\r\n?/g, "\n");
      const lines = source.split("\n");
      const result = [];
      let plainLines = [];

      function flushPlain() {
        if (!plainLines.length) return;
        parsePlainTemplateBlocks(plainLines.join("\n")).forEach(function(item) {
          if (item.text) result.push(item);
        });
        plainLines = [];
      }

      let index = 0;
      while (index < lines.length) {
        const line = lines[index];
        const tagOnly = String(line || "").match(/^\s*\[([^\]]+)\]\s*$/);

        if (tagOnly) {
          let nextIndex = index + 1;
          while (nextIndex < lines.length && !String(lines[nextIndex] || "").trim()) nextIndex += 1;
          if (nextIndex < lines.length && getTemplateQuoteMeta(lines[nextIndex])) {
            const quoted = readQuotedTemplateBlock(lines, nextIndex, tagOnly[1].trim());
            if (quoted) {
              flushPlain();
              if (quoted.entry.text) result.push(quoted.entry);
              index = quoted.endIndex + 1;
              continue;
            }
          }
        }

        if (getTemplateQuoteMeta(line)) {
          const quoted = readQuotedTemplateBlock(lines, index, null);
          if (quoted) {
            flushPlain();
            if (quoted.entry.text) result.push(quoted.entry);
            index = quoted.endIndex + 1;
            continue;
          }
        }

        plainLines.push(line);
        index += 1;
      }

      flushPlain();
      return result;
    }


    function makeShortTemplateTag(text, index) {
      const stopWords = new Set([
        "ваша", "ваш", "ваши", "вам", "вас", "вы", "в", "на", "по", "к", "и", "или", "если", "для", "при", "это", "так", "как", "что",
        "сейчас", "пожалуйста", "подскажите", "пришлите", "предоставьте", "создайте", "нужно", "можно", "будет", "быть", "данной", "данный", "данное"
      ]);
      const words = String(text || "")
        .toLowerCase()
        .replace(/ё/g, "е")
        .match(/[a-zа-я0-9]+/gi) || [];
      let base = words.find(function(word) {
        return word.length > 1 && !stopWords.has(word);
      }) || words[0] || ("шаб" + (index + 1));
      if (/^\d+$/.test(base)) base = "шаб" + base;
      return base.slice(0, 10);
    }

    function ensureTemplateTags(phrases) {
      const usedTags = new Map();
      return phrases.map(function(item, index) {
        const nextItem = Object.assign({}, item);
        let baseTag = nextItem.tag ? String(nextItem.tag).trim() : makeShortTemplateTag(nextItem.text, index);
        if (!baseTag) baseTag = "шаб" + (index + 1);
        let tag = baseTag;
        let counter = usedTags.get(baseTag) || 0;
        if (counter > 0) tag = (baseTag.slice(0, 8) + (counter + 1));
        usedTags.set(baseTag, counter + 1);
        nextItem.tag = tag;
        return nextItem;
      });
    }

    function templateLabelFromFile(file) {
      const parts = file.webkitRelativePath ? file.webkitRelativePath.split("/").filter(Boolean) : [file.name];
      const name = file.name.replace(/\.txt$/i, "");
      const folder = parts.length > 2 ? parts[parts.length - 2] : "";
      return folder ? folder + " / " + name : name;
    }

    function templateFolderFromFile(file) {
      const parts = file.webkitRelativePath ? file.webkitRelativePath.split("/").filter(Boolean) : [];
      if (parts.length > 2) return parts[parts.length - 2];
      return "Остальные шаблоны";
    }

    async function loadTemplateFiles(files) {
      if (templateInstallStandardMode) {
        await installStandardTemplateFiles(files);
        return;
      }
      standardTemplatesActive = false;
      standardTemplatesEnabled = false;
      updateStandardTemplatesButton();
      const nextTemplateFiles = [];

      for (const file of files) {
        if (!/\.txt$/i.test(file.name)) continue;
        const text = await file.text();
        const phrases = parseTemplateTxt(text).filter(function(item) {
          return item.text;
        });

        if (phrases.length) {
          nextTemplateFiles.push({
            label: templateLabelFromFile(file),
            folder: templateFolderFromFile(file),
            phrases: phrases
          });
        }
      }

      loadedTemplateFiles = nextTemplateFiles;
      templateFiles = loadedTemplateFiles.slice();
      currentTemplateIndex = 0;
      currentTemplateFolder = null;
      fallbackMsg.style.display = templateFiles.length ? "none" : "block";
      templatesView.classList.add("templates-loading");
      templateMenu.innerHTML = "";
      templateBoard.innerHTML = "";
      animateTemplateLoadBar(function() {
        renderTemplateFolderBar();
        renderTemplateMenu();
        renderTemplateBoard();
        templatesView.classList.remove("templates-loading");
      });
    }

    function animateTemplateLoadBar(done) {
      if (!templateLoadBar) return;
      templateLoadBar.classList.add("active");
      templateLoadBar.style.transition = "none";
      templateLoadBar.style.width = "0";

      window.setTimeout(function() {
        templateLoadBar.style.transition = "width .28s ease-out";
        templateLoadBar.style.width = "47%";
      }, 20);

      window.setTimeout(function() {
        templateLoadBar.style.transition = "width 1.52s cubic-bezier(.2,.8,.25,1)";
        templateLoadBar.style.width = "59%";
      }, 300);

      window.setTimeout(function() {
        templateLoadBar.style.transition = "width .12s ease-out";
        templateLoadBar.style.width = "100%";
      }, 1860);

      window.setTimeout(function() {
        if (typeof done === "function") done();
        templateLoadBar.classList.remove("active");
        templateLoadBar.style.transition = "opacity .2s ease";
        templateLoadBar.style.width = "0";
      }, 2000);
    }

    function animateThinLoadBar(bar) {
      if (!bar) return;
      bar.classList.add("active");
      bar.style.transition = "none";
      bar.style.width = "0";

      window.setTimeout(function() {
        bar.style.transition = "width .25s ease-out";
        bar.style.width = "48%";
      }, 20);

      window.setTimeout(function() {
        bar.style.transition = "width .45s cubic-bezier(.2,.8,.25,1)";
        bar.style.width = "76%";
      }, 270);

      window.setTimeout(function() {
        bar.style.transition = "width .16s ease-out";
        bar.style.width = "100%";
      }, 760);

      window.setTimeout(function() {
        bar.classList.remove("active");
        bar.style.transition = "opacity .2s ease";
        bar.style.width = "0";
      }, 1040);
    }

    function animateConsoleLoadBar(done) {
      if (!commentsContainer) {
        if (typeof done === "function") done();
        return;
      }

      savedCommentsText = getCommentsValue();
      consoleVisible = true;
      const runId = ++consoleLoadRunId;
      commentsContainer.innerHTML = [
        '<div class="header">Console</div>',
        '<div class="console-loading-panel">',
        '<div class="console-title">RUCASH WEB Afterburner&gt; loading console</div>',
        '<div id="consoleLoadOutput" class="console-load-output">',
        '<div class="console-line">boot sequence initialized</div>',
        '<div class="console-line">app version: ' + escapeHtml(getAppVersionText()) + ' | date: ' + escapeHtml(getAppVersionDateText()) + '</div>',
        '<div class="console-line">cash-desk database: ' + escapeHtml(getKassaDatabaseVersionText()) + '</div>',
        '</div>',
        '<div class="console-load-track"><div id="consoleLoadBar" class="console-load-bar"></div></div>',
        '</div>'
      ].join("");

      const bar = document.getElementById("consoleLoadBar");
      const output = document.getElementById("consoleLoadOutput");
      function addBootLine(text) {
        if (runId !== consoleLoadRunId || !output) return;
        const line = document.createElement("div");
        line.className = "console-line";
        line.textContent = text;
        output.appendChild(line);
      }
      function step(delay, width, text, transition) {
        window.setTimeout(function() {
          if (runId !== consoleLoadRunId || !bar) return;
          if (transition) bar.style.transition = transition;
          bar.style.width = width;
          if (text) addBootLine(text);
        }, delay);
      }

      step(20, "32%", "loading local support core...", "width .38s ease-out");
      step(460, "61%", "mounting console input channel...", "width .62s cubic-bezier(.2,.8,.25,1)");
      step(1120, "86%", "cash-desk database: " + getKassaDatabaseVersionText(), "width .48s cubic-bezier(.2,.8,.25,1)");
      step(1640, "100%", "console ready", "width .18s ease-out");

      window.setTimeout(function() {
        if (runId !== consoleLoadRunId || !consoleVisible) return;
        if (typeof done === "function") done();
      }, 1860);
    }

    function escapeHtml(value) {
      return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function getCommentsValue() {
      const commentsField = document.getElementById("comments");
      return commentsField ? commentsField.value : savedCommentsText;
    }

    function setCommentsValue(value) {
      savedCommentsText = String(value || "");
      const commentsField = document.getElementById("comments");
      if (commentsField) commentsField.value = savedCommentsText;
    }

    function readConsoleHistory() {
      try {
        const raw = localStorage.getItem(CONSOLE_HISTORY_KEY);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed.map(String).slice(-CONSOLE_HISTORY_LIMIT) : [];
      } catch (error) {
        return [];
      }
    }

    function writeConsoleHistory() {
      consoleHistory = consoleHistory.slice(-CONSOLE_HISTORY_LIMIT);
      try { localStorage.removeItem(CONSOLE_HISTORY_KEY); } catch (error) {}
    }

    function getAppVersionText() {
      return sidebarVersion ? String(sidebarVersion.textContent || "").trim() : "unknown";
    }

    function getAppVersionDateText() {
      return sidebarVersion ? String(sidebarVersion.getAttribute("title") || "").trim() : "unknown";
    }

    function getKassaDatabaseVersionText() {
      return kassaDatabaseVersion || "Версия базы не указана";
    }

    function formatSyncBadgeDate(date) {
      const value = date instanceof Date ? date : new Date();
      const day = String(value.getDate()).padStart(2, "0");
      const month = String(value.getMonth() + 1).padStart(2, "0");
      const year = value.getFullYear();
      const hours = String(value.getHours()).padStart(2, "0");
      const minutes = String(value.getMinutes()).padStart(2, "0");
      return day + "." + month + "." + year + " " + hours + ":" + minutes;
    }

    function getLastSyncDateText() {
      try {
        return localStorage.getItem(SYNC_DATE_KEY) || "03.06.2026 13:40";
      } catch (error) {
        return "03.06.2026 13:40";
      }
    }

    function setLastSyncDateNow() {
      const value = formatSyncBadgeDate(new Date());
      try {
        localStorage.setItem(SYNC_DATE_KEY, value);
      } catch (error) {}
      return value;
    }

    function getConsoleBootLines() {
      return [
        "Rucash Support System [Ver. WEB 3.2]",
        "RUCASH WEB Afterburner> boot --local",
        "app version: " + getAppVersionText() + " | date: " + getAppVersionDateText(),
        "cash-desk database: " + getKassaDatabaseVersionText(),
        "support core: loaded",
        "manual automation channel: ready",
        "active theme: " + (themeSelect && themeSelect.options[themeSelect.selectedIndex] ? themeSelect.options[themeSelect.selectedIndex].textContent : "unknown"),
        "type help for local commands."
      ];
    }

    function ensureConsoleHistory() {
      if (!consoleHistory.length) {
        consoleHistory = getConsoleBootLines();
        writeConsoleHistory();
      }
    }

    function getConsoleOutputElements() {
      const outputs = [];
      const notesHost = document.getElementById("notesConsoleHost");
      if (notesConsoleVisible && notesHost) {
        const notesOutput = notesHost.querySelector("#consoleOutput");
        if (notesOutput) outputs.push(notesOutput);
      }
      if (commentsContainer) {
        const afterburnerOutput = commentsContainer.querySelector("#consoleOutput");
        if (afterburnerOutput) outputs.push(afterburnerOutput);
      }
      const fallback = document.getElementById("consoleOutput");
      if (fallback) outputs.push(fallback);
      return Array.from(new Set(outputs));
    }

    function getConsoleOutputElement() {
      const outputs = getConsoleOutputElements();
      return outputs.length ? outputs[0] : null;
    }

    function appendConsoleLineToOutput(output, text) {
      if (!output) return;
      const line = document.createElement("div");
      line.className = "console-line";
      line.textContent = text;
      output.appendChild(line);
      const panel = output.closest(".console-panel") || document.querySelector(".console-panel");
      if (panel) panel.scrollTop = panel.scrollHeight;
    }

    function appendConsoleDomLine(text) {
      const outputs = getConsoleOutputElements();
      if (!outputs.length) return;
      outputs.forEach(function(output) {
        appendConsoleLineToOutput(output, text);
      });
    }

    function appendConsoleLine(text, skipHistory) {
      appendConsoleDomLine(text);
      if (!skipHistory) {
        consoleHistory.push(String(text || ""));
        writeConsoleHistory();
      }
    }

    function saveConsoleDomHistory() {
      const output = getConsoleOutputElement();
      if (!output) return;
      consoleHistory = Array.from(output.querySelectorAll(".console-line")).map(function(line) {
        return line.textContent || "";
      }).slice(-CONSOLE_HISTORY_LIMIT);
      writeConsoleHistory();
    }

    function clearConsoleHistory() {
      consoleHistory = [];
      writeConsoleHistory();
      getConsoleOutputElements().forEach(function(output) { output.innerHTML = ""; });
      appendConsoleLine("console history cleared", true);
    }

    function restartConsole() {
      consoleHistory = getConsoleBootLines().concat(["console restarted"]);
      writeConsoleHistory();
      animateConsoleLoadBar(showAfterburnerConsole);
    }

    function restoreCommentsPanel() {
      if (!commentsContainer) return;
      saveConsoleDomHistory();
      consoleLoadRunId += 1;
      commentsContainer.innerHTML = '<div class="header">Комментарии</div><textarea id="comments" placeholder="Введите ваш комментарий..." rows="8">' + escapeHtml(savedCommentsText) + '</textarea>';
      consoleVisible = false;
    }

    function initializeConsoleClosedState() {
      consoleLoadRunId += 1;
      consoleVisible = false;
      notesConsoleVisible = false;
      consoleHistory = [];
      try { localStorage.removeItem(CONSOLE_HISTORY_KEY); } catch (error) {}
      if (commentsContainer) {
        commentsContainer.innerHTML = '<div class="header">Комментарии</div><textarea id="comments" placeholder="Введите ваш комментарий..." rows="8"></textarea>';
      }
      const notesHost = document.getElementById("notesConsoleHost");
      if (notesHost) notesHost.remove();
      if (notesArea) notesArea.hidden = false;
      const notesSection = document.getElementById("notesSection");
      const notesSummary = notesSection ? notesSection.querySelector("summary") : null;
      if (notesSummary) notesSummary.textContent = "Блокнот";
      notesEnterCommandMode = false;
      updateNotesCommandMode();
    }

    const CONSOLE_THEME_COMMANDS = Object.freeze({
      main: "main",
      reddy: "reddy",
      reddystyle: "reddy",
      standard: "blue",
      standart: "blue",
      blue: "blue",
      red: "red",
      rage: "red",
      ragemode: "red",
      crimson: "red",
      green: "green",
      emerald: "green",
      yellow: "yellow",
      creepy: "yellow",
      black: "black",
      sunlesshole: "black",
      abyss: "black",
      sakura: "pink",
      pink: "pink",
      purple: "purple",
      indigo: "purple",
      imperial: "white",
      white: "white",
      ruby: "blackred",
      rubin: "blackred",
      blackred: "blackred",
      freshness: "lightgreen",
      hazyfresh: "lightgreen",
      lightgreen: "lightgreen",
      cyan: "cyan",
      seadark: "cyan",
      darkbreeze: "cyan",
      teal: "teal",
      sealight: "teal",
      lightbreeze: "teal",
      imperialblue: "lightneutral",
      lightneutral: "lightneutral",
      sky: "lightblue",
      lightsky: "lightblue",
      skyblue: "lightblue",
      lightblue: "lightblue",
      standartdark: "amoled",
      standarddark: "amoled",
      midnight: "amoled",
      amoled: "amoled",
      amber: "amber",
      nordic: "nord",
      nord: "nord"
    });

    function normalizeConsoleCommand(value) {
      return String(value || "").trim().toLowerCase().replace(/[\s_-]+/g, "");
    }

    function runConsoleThemeCommand(clean) {
      const directKey = normalizeConsoleCommand(clean);
      const themeKey = directKey.startsWith("theme") && directKey.length > 5
        ? directKey.slice(5)
        : directKey;
      const themeValue = CONSOLE_THEME_COMMANDS[themeKey];
      if (!themeValue) return false;
      applyTheme(themeValue, true);
      appendConsoleLine("theme changed to " + getThemeOptionText(themeValue));
      return true;
    }

    function appendConsoleLines(lines) {
      (Array.isArray(lines) ? lines : [lines]).forEach(function(line) {
        appendConsoleLine(line);
      });
    }

    function forceSyncEditedHtmlCopy() {
      if (kassaSyncing) return;
      kassaSyncing = true;
      applyRucashManagerRule(kassaData);
      applyRucashManagerRule(kassaArchive);
      applyDefaultKassaAliases(kassaData);
      applyDefaultKassaAliases(kassaArchive);
      kassaDatabaseVersion = "Версия базы " + formatKassaVersionDate();
      updateKassaDbVersionBadge(activeView === "kassa");
      if (kassaUnsyncBadge) {
        kassaUnsyncBadge.hidden = false;
        kassaUnsyncBadge.classList.add("syncing");
        kassaUnsyncBadge.textContent = "синхронизация";
      }
      animateThinLoadBar(kassaLoadBar);
      window.setTimeout(function() {
        kassaUnsynced = false;
        kassaSyncing = false;
        setLastSyncDateNow();
        updateKassaUnsyncBadge();
        renderKassaResults(getVisibleKassaList());
        if (currentKassaDetailsItem) showKassaDetails(currentKassaDetailsItem);
        downloadEditedHtmlCopy();
        appendConsoleLine("sync complete: saved on the site");
      }, 650);
    }

    function deleteKnowledgeDatabase() {
      databaseCards = [];
      activeDatabaseEditCardId = null;
      databaseEditMode = false;
      writeDatabaseCards();
      renderDatabaseCards();
      animateThinLoadBar(databaseLoadBar);
      markDatabaseCardsUnsynced();
      showToast("База данных очищена", 1000);
    }

    function deleteKassaDatabase() {
      kassaData = [];
      kassaArchive = [];
      currentKassaDetailsItem = null;
      kassaArchiveMode = false;
      kassaDeleteMode = false;
      kassaRestoreMode = false;
      kassaDeleteSelection.clear();
      kassaRestoreSelection.clear();
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState("Загрузите базу данных");
      updateKassaDbVersionBadge(activeView === "kassa");
      animateThinLoadBar(kassaLoadBar);
      markKassaUnsynced();
      showToast("База касс очищена", 1000);
    }

    function parseSystemDateValue(value) {
      const source = String(value || "").trim();
      let match = source.match(/(\d{4})[.\/-](\d{1,2})[.\/-](\d{1,2})/);
      if (!match) {
        match = source.match(/(\d{2})[.\/-](\d{1,2})[.\/-](\d{1,2})/);
        if (match) match = [match[0], "20" + match[1], match[2], match[3]];
      }
      if (!match) return null;
      const year = Number(match[1]);
      const month = Number(match[2]);
      const day = Number(match[3]);
      if (!year || !month || !day) return null;
      return new Date(year, month - 1, day);
    }

    function getDaysSinceDate(value) {
      const date = parseSystemDateValue(value);
      if (!date) return "unknown";
      const now = new Date();
      const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      return Math.max(0, Math.floor((today.getTime() - date.getTime()) / 86400000));
    }

    function getPublicConsoleHelpLines() {
      return [
        "help - Show public console commands.",
        "clean - Clear console history.",
        "clean cash - Clear local site cache and user-entered data.",
        "restart - Restart the console session.",
        "system info - Show application and database status.",
        "status - Show local module status.",
        "theme - Show the active theme.",
        "theme <name> - Apply a theme by name.",
        "settings - Toggle settings mode.",
        "sync - Download the synchronized edited HTML file.",
        "unsync - Show the not synchronized badge.",
        "restore standart - Restore factory standard templates.",
        "delete standart - Remove standard templates.",
        "delete db - Remove cards from the Database section.",
        "delete db kassa - Remove cash-desk database and archive."
      ];
    }

    function getAdminConsoleHelpLines() {
      return getPublicConsoleHelpLines().concat([
        "jud - Switch document language and direction to Hebrew mode.",
        "hello kitty - Apply the Sakura theme.",
        "delete all - Hide the side navigation panel.",
        "show all - Restore the side navigation panel.",
        "ban - Deny a restricted action with an insufficient-rights message.",
        "admin - Open Melbet admin and management admin panels.",
        "help admin - Show all public and hidden console commands.",
        "admin password - Print the stored admin password phrase.",
        "add support - Add a support assignee and YouTrack URL.",
        "delete support - Hide a support assignee from selector lists.",
        "hide - Hide the console opened from the notepad command mode.",
        "ban pulpy - Legacy local easter command.",
        "ban TN - Legacy local easter command."
      ]);
    }

    function handlePendingConsoleAction(clean) {
      if (!pendingConsoleAction) return false;
      if (pendingConsoleAction.type === "add-support-name") {
        const name = String(clean || "").trim();
        if (!name) {
          pendingConsoleAction = null;
          appendConsoleLine("Отменено");
          return true;
        }
        pendingConsoleAction = { type: "add-support-url", name: name };
        appendConsoleLine("Введите ссылку YT");
        return true;
      }
      if (pendingConsoleAction.type === "add-support-url") {
        const url = String(clean || "").trim();
        addCustomSupport(pendingConsoleAction.name, url);
        pendingConsoleAction = null;
        appendConsoleLine("Успешно");
        return true;
      }
      if (pendingConsoleAction.type === "delete-support") {
        const source = String(clean || "").trim();
        const index = /^\d+$/.test(source) ? Number(source) : 0;
        if (!index || index < 1 || index > pendingConsoleAction.names.length) {
          pendingConsoleAction = null;
          appendConsoleLine("Отменено");
          return true;
        }
        hideSupportByName(pendingConsoleAction.names[index - 1]);
        pendingConsoleAction = null;
        appendConsoleLine("Успешно");
        return true;
      }
      pendingConsoleAction = null;
      return false;
    }

    function startAddSupportConsoleFlow() {
      pendingConsoleAction = { type: "add-support-name" };
      appendConsoleLine("введите имя");
    }

    function startDeleteSupportConsoleFlow() {
      const names = getVisibleSupports().map(function(item) { return item.name; });
      if (!names.length) {
        appendConsoleLine("Отменено");
        return;
      }
      names.forEach(function(name, index) {
        appendConsoleLine((index + 1) + ". " + name);
      });
      pendingConsoleAction = { type: "delete-support", names: names };
    }

    function cleanSiteCache() {
      const keys = [
        CONSOLE_HISTORY_KEY,
        SUPPORT_LIST_KEY,
        SUPPORT_HIDDEN_KEY,
        TICKET_DRAFT_KEY,
        RESERVE_DRAFT_KEY,
        EXECUTOR_KEY,
        EXECUTOR_KEY + "Reserve",
        CONVERTER_MODE_KEY,
        RETENTION_UNLOCK_KEY,
        RETENTION_DRAFT_KEY,
        KASSA_MODE_KEY,
        TEMPLATE_FAVORITES_KEY,
        STANDARD_TEMPLATE_CACHE_KEY,
        SYNC_DATE_KEY,
        typeof NOTES_KEY !== "undefined" ? NOTES_KEY : "supportNotes"
      ];
      keys.forEach(function(key) {
        try { localStorage.removeItem(key); } catch (error) {}
      });
      consoleHistory = getConsoleBootLines();
      writeConsoleHistory();
      customSupports = [];
      hiddenSupports.clear();
      renderSupportOptions();
      if (notesArea) {
        notesArea.value = "";
        saveNotes();
      }
      if (inputText) {
        inputText.value = "";
        transform();
      }
      if (reserveInputText) {
        reserveInputText.value = "";
        renderReserveFromState();
      }
      loadedTemplateFiles = [];
      templateFavorites = { standard: [], loading: [] };
      writeTemplateFavorites();
      if (!standardTemplatesEnabled) {
        templateFiles = [];
        currentTemplateIndex = 0;
        currentTemplateFolder = null;
        renderTemplateFolderBar();
        renderTemplateMenu();
        renderTemplateBoard();
      }
      kassaFilterMode = "all";
      updateKassaModeSwitch();
      renderKassaResults(getVisibleKassaList());
      getConsoleOutputElements().forEach(function(output) { output.innerHTML = ""; });
      consoleHistory.forEach(function(line) { appendConsoleDomLine(line); });
      appendConsoleLine("cache cleaned");
    }

    function showSystemInfo() {
      const storageOk = (function() {
        try {
          const key = "webL031StorageTest";
          localStorage.setItem(key, "1");
          localStorage.removeItem(key);
          return true;
        } catch (error) {
          return false;
        }
      })();
      appendConsoleLines([
        "system info",
        "app version: " + getAppVersionText(),
        "app date: " + getAppVersionDateText(),
        "cash-desk database: " + getKassaDatabaseVersionText(),
        "cash-desk rows: active " + kassaData.length + " | archive " + kassaArchive.length,
        "templates: standard " + (STANDARD_TEMPLATE_SOURCES.length ? "yes" : "no") + " | loaded custom files " + loadedTemplateFiles.length + " | active mode " + (standardTemplatesEnabled ? "standard" : "loading"),
        "support assignees: visible " + getVisibleSupports().length + " | hidden " + hiddenSupports.size,
        "database cards: " + databaseCards.length,
        "current view: " + activeView,
        "cash-desk filter: " + kassaFilterMode,
        "theme: " + (themeSelect && themeSelect.options[themeSelect.selectedIndex] ? themeSelect.options[themeSelect.selectedIndex].textContent : "unknown"),
        "unsynced: " + (kassaUnsynced ? "yes" : "no"),
        "xlsx parser: " + (window.XLSX ? "loaded" : "not loaded"),
        "local storage: " + (storageOk ? "available" : "blocked"),
        "console history lines: " + consoleHistory.length,
        "days since app update: " + getDaysSinceDate(getAppVersionDateText()),
        "days since db update: " + getDaysSinceDate(getKassaDatabaseVersionText())
      ]);
    }


    function showConsoleHelp(includeHidden) {
      appendConsoleLines(includeHidden ? getAdminConsoleHelpLines() : getPublicConsoleHelpLines());
    }


    function handleConsoleCommand(command) {
      const clean = String(command || "").trim();
      const cleanLower = clean.toLowerCase();
      appendConsoleLine("RUCASH> " + clean);
      if (handlePendingConsoleAction(clean)) return;
      if (!clean) return;
      if (cleanLower === "clean" || cleanLower === "clear") {
        clearConsoleHistory();
        return;
      }
      if (cleanLower === "clean cash") {
        cleanSiteCache();
        return;
      }
      if (cleanLower === "restart") {
        restartConsole();
        return;
      }
      if (cleanLower === "system info") {
        showSystemInfo();
        return;
      }
      if (cleanLower === "help") {
        showConsoleHelp(false);
        return;
      }
      if (cleanLower === "help admin") {
        showConsoleHelp(true);
        return;
      }
      if (cleanLower === "add support") {
        startAddSupportConsoleFlow();
        return;
      }
      if (cleanLower === "delete support") {
        startDeleteSupportConsoleFlow();
        return;
      }
      if (cleanLower === "hide") {
        appendConsoleLine("console hidden");
        notesEnterCommandMode = false;
        updateNotesCommandMode();
        if (notesConsoleVisible) restoreNotesConsole();
        else restoreCommentsPanel();
        return;
      }
      if (cleanLower === "retention") {
        setRetentionUnlocked(true, true);
        return;
      }
      if (cleanLower === "status") {
        appendConsoleLine("support pipeline: online | parser: ready | afterburner: standby");
        return;
      }
      if (cleanLower === "theme") {
        appendConsoleLine("active theme: " + themeSelect.options[themeSelect.selectedIndex].textContent);
        return;
      }
      if (cleanLower === "settings") {
        toggleSettingsMode("console");
        appendConsoleLine("settings mode: " + (settingsModeActive ? "on" : "off"));
        return;
      }
      if (cleanLower === "setting hide") {
        const disabled = toggleSettingsGearDisabled();
        appendConsoleLine("settings button: " + (disabled ? "disabled" : "enabled"));
        return;
      }
      if (cleanLower === "sync") {
        forceSyncEditedHtmlCopy();
        return;
      }
      if (cleanLower === "unsync") {
        markKassaUnsynced();
        appendConsoleLine("unsynced badge enabled");
        return;
      }
      if (cleanLower === "restore standart" || cleanLower === "restore standard") {
        restoreDefaultStandardTemplates();
        appendConsoleLine("standard templates restored to factory defaults");
        return;
      }
      if (cleanLower === "delete standart" || cleanLower === "delete standard") {
        deleteStandardTemplates();
        appendConsoleLine("standard templates deleted");
        return;
      }
      if (cleanLower === "delete db kassa") {
        deleteKassaDatabase();
        appendConsoleLine("cash-desk database deleted");
        return;
      }
      if (cleanLower === "delete db") {
        deleteKnowledgeDatabase();
        appendConsoleLine("database cards deleted");
        return;
      }
      if (cleanLower === "jud") {
        document.documentElement.lang = "he";
        document.documentElement.dir = "rtl";
        appendConsoleLine("language changed to Hebrew mode");
        return;
      }
      if (cleanLower === "hello kitty") {
        applyTheme("pink", true);
        appendConsoleLine("theme changed to Sakura");
        return;
      }
      if (cleanLower === "delete all") {
        const dock = document.getElementById("typeDock");
        if (dock) dock.hidden = true;
        appendConsoleLine("side navigation hidden");
        return;
      }
      if (cleanLower === "show all") {
        const dock = document.getElementById("typeDock");
        if (dock) dock.hidden = false;
        appendConsoleLine("side navigation restored");
        return;
      }
      if (cleanLower === "ban") {
        appendConsoleLine("Request denied: insufficient rights");
        return;
      }
      if (cleanLower === "admin") {
        window.open("https://vpadmin.mbkpartners.ru/admin/melbet", "_blank", "noopener");
        window.open("https://managment.io/admin/", "_blank", "noopener");
        appendConsoleLine("admin panels opened");
        return;
      }
      if (cleanLower === "admin password") {
        appendConsoleLine("3QZku5 3SMZqh");
        return;
      }
      if (cleanLower === "ban pulpy") {
        appendConsoleLine("you are fired in disgrace");
        return;
      }
      if (cleanLower === "ban tn") {
        appendConsoleLine("this notorious criminal was never caught");
        return;
      }
      if (runConsoleThemeCommand(clean)) return;
      appendConsoleLine("unknown command: " + clean);
    }

    function showAfterburnerConsole() {
      if (!commentsContainer) return;
      savedCommentsText = getCommentsValue();
      ensureConsoleHistory();
      commentsContainer.innerHTML = [
        '<div class="header">Console</div>',
        '<div class="console-panel">',
        '<div id="consoleOutput"></div>',
        '<div class="console-input-row"><span class="console-prompt">RUCASH&gt;</span><input id="consoleInput" class="console-input" autocomplete="off" spellcheck="false"></div>',
        '</div>'
      ].join("");
      const output = commentsContainer.querySelector("#consoleOutput");
      consoleHistory.forEach(function(line) {
        appendConsoleLineToOutput(output, line);
      });
      consoleVisible = true;
      const consoleInput = commentsContainer.querySelector(".console-input");
      if (consoleInput) {
        consoleInput.focus();
        consoleInput.addEventListener("keydown", function(event) {
          if (event.key !== "Enter") return;
          event.preventDefault();
          handleConsoleCommand(consoleInput.value);
          consoleInput.value = "";
        });
      }
    }

    function getCurrentTemplateFavoriteMode() {
      return standardTemplatesEnabled ? "standard" : "loading";
    }

    function getCurrentTemplateFavorites() {
      const mode = getCurrentTemplateFavoriteMode();
      return Array.isArray(templateFavorites[mode]) ? templateFavorites[mode] : [];
    }

    function templateFavoriteKey(item) {
      return [
        String(item && item.folder || "Без папки"),
        String(item && item.tag || ""),
        String(item && item.text || "")
      ].join("\u241f");
    }

    function isTemplateFavorite(item) {
      const key = templateFavoriteKey(item);
      return getCurrentTemplateFavorites().some(function(saved) {
        return templateFavoriteKey(saved) === key;
      });
    }

    function toggleTemplateFavorite(item) {
      const mode = getCurrentTemplateFavoriteMode();
      const list = Array.isArray(templateFavorites[mode]) ? templateFavorites[mode] : [];
      const key = templateFavoriteKey(item);
      const index = list.findIndex(function(saved) { return templateFavoriteKey(saved) === key; });
      if (index >= 0) {
        list.splice(index, 1);
        showToast("Удалено из Избранного", 900);
      } else {
        list.push({
          tag: item.tag ? String(item.tag) : null,
          text: String(item.text || ""),
          folder: String(item.folder || "Без папки"),
          label: String(item.label || "")
        });
        showToast("Добавлено в Избранное", 900);
      }
      templateFavorites[mode] = list;
      writeTemplateFavorites();
      renderTemplateFolderBar();
      renderTemplateBoard();
    }

    function getTemplateFolders() {
      const folders = [TEMPLATE_FAVORITES_FOLDER];
      templateFiles.forEach(function(file) {
        const folder = file.folder || "Без папки";
        if (folder !== TEMPLATE_FAVORITES_FOLDER && !folders.includes(folder)) folders.push(folder);
      });
      return folders;
    }


    (function rearrangeTemplateControls() {
      const search = document.getElementById("templateSearch");
      const folders = document.getElementById("templateFolderBar");
      const toolbar = document.querySelector("#templatesView .tpl-toolbar");
      const header = document.querySelector("#tabsBar .brand-title");
      if (search && folders && toolbar && header) {
        header.insertBefore(search, folders);
        toolbar.appendChild(folders);
        search.style.width = "min(320px, 30vw)";
        search.style.minHeight = "32px";
        search.style.padding = "6px 10px";
        folders.style.borderLeft = "0";
        folders.style.marginLeft = "0";
        folders.style.padding = "0";
        folders.style.flex = "1 1 100%";
        toolbar.style.flexWrap = "wrap";
      }
    })();
    function renderTemplateFolderBar() {
      updateSectionTitleTemplateState();
      if (!templateFolderBar) return;
      const folders = getTemplateFolders();
      const shouldShow = activeView === "templates";
      templateFolderBar.hidden = !shouldShow;
      templateFolderBar.innerHTML = "";
      if (!shouldShow) return;

      const addFolderButton = function(label, folderValue) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "template-folder-btn" + (currentTemplateFolder === folderValue ? " active" : "");
        button.textContent = label;
        button.addEventListener("click", function(event) {
          if (templateFolderDragSuppressClick) {
            event.preventDefault();
            event.stopPropagation();
            templateFolderDragSuppressClick = false;
            return;
          }
          currentTemplateFolder = folderValue;
          renderTemplateFolderBar();
          renderTemplateBoard();
        });
        templateFolderBar.appendChild(button);
      };

      folders.forEach(function(folder) {
        addFolderButton(folder, folder);
      });
    }

    function renderTemplateMenu() {
      templateMenu.innerHTML = "";
    }

    function getTemplateSearchVariants(query) {
      return [
        query,
        convertTemplateLayout(query, enToRuTemplate),
        convertTemplateLayout(query, ruToEnTemplate)
      ].filter(Boolean);
    }

    function getTemplateEntriesFromFiles(files) {
      return files.flatMap(function(file) {
        const folder = file.folder || "Без папки";
        return (file.phrases || []).map(function(phrase) {
          return {
            tag: phrase.tag || null,
            text: phrase.text || "",
            folder: folder,
            label: file.label || folder
          };
        });
      });
    }

    function getVisibleTemplates() {
      const query = templateSearch.value.toLowerCase().trim();
      let phrases;
      if (currentTemplateFolder === TEMPLATE_FAVORITES_FOLDER) {
        phrases = getCurrentTemplateFavorites().map(function(item) {
          return {
            tag: item.tag || null,
            text: item.text || "",
            folder: item.folder || "Без папки",
            label: item.label || ""
          };
        });
      } else {
        const visibleFiles = currentTemplateFolder
          ? templateFiles.filter(function(file) { return (file.folder || "Без папки") === currentTemplateFolder; })
          : templateFiles;
        phrases = getTemplateEntriesFromFiles(visibleFiles);
      }

      if (!query) return phrases;
      const variants = getTemplateSearchVariants(query);

      return phrases.filter(function(phrase) {
        const phraseText = phrase.text.toLowerCase();
        const tag = phrase.tag ? phrase.tag.toLowerCase() : "";
        return variants.some(function(variant) {
          return phraseText.includes(variant) || tag.includes(variant);
        });
      });
    }

    function renderTemplateBoard() {
      templateBoard.innerHTML = "";

      getVisibleTemplates().forEach(function(phrase) {
        const card = document.createElement("div");
        card.className = "tpl-card" + (templateExpandAll ? " expanded" : "");

        const pre = document.createElement("pre");
        if (templateShowTags && phrase.tag) {
          const tag = document.createElement("span");
          tag.className = "tpl-tag";
          tag.textContent = "[" + phrase.tag + "]";
          pre.appendChild(tag);
          pre.appendChild(document.createTextNode(phrase.text));
        } else {
          pre.textContent = phrase.text;
        }

        const actions = document.createElement("div");
        actions.className = "tpl-card-actions";

        const favorite = isTemplateFavorite(phrase);
        const starButton = document.createElement("button");
        starButton.className = "tpl-star" + (favorite ? " active" : "");
        starButton.type = "button";
        starButton.textContent = favorite ? "★" : "☆";
        starButton.title = favorite ? "Удалить из Избранного" : "Добавить в Избранное";
        starButton.setAttribute("aria-label", starButton.title);
        starButton.addEventListener("click", function(event) {
          event.stopPropagation();
          toggleTemplateFavorite(phrase);
        });

        const expandButton = document.createElement("button");
        expandButton.className = "tpl-expand";
        expandButton.type = "button";
        expandButton.textContent = templateExpandAll ? "▲" : "▼";
        expandButton.addEventListener("click", function(event) {
          event.stopPropagation();
          card.classList.toggle("expanded");
          expandButton.textContent = card.classList.contains("expanded") ? "▲" : "▼";
        });

        card.addEventListener("click", function(event) {
          const prefix = event.ctrlKey ? "Здравствуйте! " : "";
          copyText(prefix + phrase.text);
          templateSearch.value = "";
          renderTemplateBoard();
        });

        actions.appendChild(starButton);
        actions.appendChild(expandButton);
        card.appendChild(pre);
        card.appendChild(actions);
        templateBoard.appendChild(card);
      });
    }

    function sanitizeTemplateExportFileName(name) {
      const clean = String(name || "Без папки")
        .replace(/[\\/:*?"<>|]+/g, "_")
        .replace(/\s+/g, " ")
        .trim();
      return clean || "Без папки";
    }

    function serializeTemplateFolderForExport(phrases) {
      return (phrases || []).map(function(phrase) {
        const tag = phrase.tag ? "[" + phrase.tag + "]\n" : "";
        return tag + String(phrase.text || "").trim();
      }).filter(Boolean).join("\n\n");
    }

    function downloadTextFile(fileName, content) {
      const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = fileName;
      anchor.style.display = "none";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(function() { URL.revokeObjectURL(url); }, 1500);
    }

    function downloadCurrentTemplateFolders() {
      const groups = new Map();
      templateFiles.forEach(function(file) {
        const folder = file.folder || "Без папки";
        if (!groups.has(folder)) groups.set(folder, []);
        (file.phrases || []).forEach(function(phrase) {
          groups.get(folder).push({ tag: phrase.tag || null, text: phrase.text || "" });
        });
      });

      const favorites = getCurrentTemplateFavorites();
      groups.set(TEMPLATE_FAVORITES_FOLDER, favorites.map(function(item) {
        return { tag: item.tag || null, text: item.text || "" };
      }));

      const entries = Array.from(groups.entries());
      entries.forEach(function(entry, index) {
        window.setTimeout(function() {
          downloadTextFile(sanitizeTemplateExportFileName(entry[0]) + ".txt", serializeTemplateFolderForExport(entry[1]));
        }, index * 120);
      });
      showToast((standardTemplatesEnabled ? "Стандартные" : "Загруженные") + " шаблоны скачиваются", 1200);
    }

    const enToRuTemplate = {
      q:"й", w:"ц", e:"у", r:"к", t:"е", y:"н", u:"г", i:"ш", o:"щ", p:"з", "[":"х", "]":"ъ",
      a:"ф", s:"ы", d:"в", f:"а", g:"п", h:"р", j:"о", k:"л", l:"д", ";":"ж", "'":"э",
      z:"я", x:"ч", c:"с", v:"м", b:"и", n:"т", m:"ь", ",":"б", ".":"ю"
    };
    const ruToEnTemplate = Object.fromEntries(Object.entries(enToRuTemplate).map(function(entry) {
      return [entry[1], entry[0]];
    }));

    function convertTemplateLayout(str, map) {
      return str.split("").map(function(char) {
        return map[char] || char;
      }).join("");
    }


    function normalizeKassaTypeCode(type) {
      const codes = normalizeKassaTypeCodes(type);
      if (codes.length) return codes[0];
      return String(type || "").trim().toUpperCase();
    }

    function normalizeKassaTypeCodes(type) {
      const raw = Array.isArray(type) ? type.join(" ") : String(type || "");
      const allowed = ["RC", "AC", "OMD", "KG"];
      const result = [];
      raw.toUpperCase().split(/[\s,;/+|]+/).forEach(function(part) {
        const code = part.trim();
        if (allowed.indexOf(code) !== -1 && result.indexOf(code) === -1) result.push(code);
      });
      return result;
    }

    function isKassaTypeField(value) {
      return normalizeKassaTypeCodes(value).length > 0;
    }

    function hasKassaTypeCode(itemOrType, code) {
      const item = itemOrType && typeof itemOrType === "object" ? itemOrType : null;
      const codes = normalizeKassaTypeCodes(item ? item.type : itemOrType);
      if (codes.indexOf(code) !== -1) return true;
      if (item && code === "OMD" && isOneMoreDepKassa(item)) return true;
      if (item && code === "KG" && isMbKassaKg(item)) return true;
      return false;
    }

    function getKassaDisplayTypeCodes(item) {
      const codes = normalizeKassaTypeCodes(item && item.type);
      if (item && isOneMoreDepKassa(item) && codes.indexOf("OMD") === -1) codes.push("OMD");
      if (item && isMbKassaKg(item) && codes.indexOf("KG") === -1) codes.push("KG");
      return ["RC", "AC", "OMD", "KG"].filter(function(code) { return codes.indexOf(code) !== -1; });
    }

    function getKassaPrimaryTypeCode(item) {
      const codes = getKassaDisplayTypeCodes(item);
      if (codes.indexOf("KG") !== -1) return "KG";
      if (codes.indexOf("OMD") !== -1) return "OMD";
      if (codes.indexOf("RC") !== -1) return "RC";
      if (codes.indexOf("AC") !== -1) return "AC";
      return "";
    }

    function normalizeKassaIdentity(value) {
      return String(value || "").toLowerCase().replace(/ё/g, "е").replace(/[^a-zа-я0-9]+/g, "");
    }

    function normalizeKassaAliasList(value) {
      const raw = Array.isArray(value) ? value.join("\n") : String(value || "");
      const seen = new Set();
      return raw
        .split(/[\n,;|]+/)
        .map(function(item) { return item.replace(/\s+/g, " ").trim(); })
        .filter(function(item) {
          const key = normalizeKassaIdentity(item);
          if (!key || seen.has(key)) return false;
          seen.add(key);
          return true;
        });
    }

    function getKassaAliases(item) {
      return normalizeKassaAliasList(item && (item.aliases || item.altNames || item.extraNames));
    }

    function addDefaultAlias(item, aliases) {
      if (!item) return;
      const current = getKassaAliases(item);
      const seen = new Set(current.map(normalizeKassaIdentity));
      aliases.forEach(function(alias) {
        const key = normalizeKassaIdentity(alias);
        if (key && !seen.has(key)) {
          current.push(alias);
          seen.add(key);
        }
      });
      if (current.length) item.aliases = current;
    }

    function applyDefaultKassaAliases(list) {
      (list || []).forEach(function(item) {
        const number = String(item && item.number || "").trim();
        const nameKey = normalizeKassaIdentity(item && item.name);
        if (number === "1383148" || nameKey === "paytronix") {
          addDefaultAlias(item, ["PayT", "Pay T", "payt", "paytronix payt", "payt paytronix"]);
        }
        if (number === "1355952" || nameKey === "thenotorious") {
          addDefaultAlias(item, ["TN"]);
        }
      });
      return list;
    }

    function getKassaLookupSource() {
      return (Array.isArray(kassaData) ? kassaData : []).concat(Array.isArray(kassaArchive) ? kassaArchive : []);
    }

    function getKassaComboText(item) {
      if (!item) return "";
      const fgValue = String(item.fg || "").trim();
      const fgPart = fgValue ? "ФГ " + fgValue.replace(/^ФГ\s*/i, "") : "";
      return [item.number, item.name, fgPart].filter(Boolean).join(" ").trim();
    }

    function findKassaByNumber(number) {
      const target = String(number || "").match(/\b\d{4,}\b/);
      const value = target ? target[0] : String(number || "").trim();
      if (!value) return null;
      return getKassaLookupSource().find(function(item) { return String(item && item.number || "").trim() === value; }) || null;
    }

    function findKassaByNameOrAlias(name) {
      const target = normalizeKassaIdentity(name);
      if (!target || target.length < 2) return null;
      const source = getKassaLookupSource();
      let exactMain = source.find(function(item) { return normalizeKassaIdentity(item && item.name) === target; });
      if (exactMain) return exactMain;
      let exactAlias = source.find(function(item) {
        return getKassaAliases(item).some(function(alias) { return normalizeKassaIdentity(alias) === target; });
      });
      if (exactAlias) return exactAlias;
      let best = null;
      let bestLength = 0;
      source.forEach(function(item) {
        const itemName = normalizeKassaIdentity(item && item.name);
        if (itemName && itemName.length >= 4 && (target.indexOf(itemName) !== -1 || itemName.indexOf(target) !== -1) && itemName.length > bestLength) {
          best = item;
          bestLength = itemName.length;
        }
      });
      if (best) return best;
      source.forEach(function(item) {
        getKassaAliases(item).forEach(function(alias) {
          const aliasKey = normalizeKassaIdentity(alias);
          if (!aliasKey || aliasKey.length < 2) return;
          if ((target.indexOf(aliasKey) !== -1 || aliasKey.indexOf(target) !== -1) && aliasKey.length > bestLength) {
            best = item;
            bestLength = aliasKey.length;
          }
        });
      });
      return best;
    }

    function findKassaByNumberOrNameOrAlias(value) {
      return findKassaByNumber(value) || findKassaByNameOrAlias(value);
    }

    function findKassaInText(text) {
      const sourceText = String(text || "");
      const target = normalizeKassaIdentity(sourceText);
      let bestByName = null;
      let bestLength = 0;
      if (target) {
        getKassaLookupSource().forEach(function(item) {
          const itemName = normalizeKassaIdentity(item && item.name);
          if (itemName && itemName.length >= 4 && target.indexOf(itemName) !== -1 && itemName.length > bestLength) {
            bestByName = item;
            bestLength = itemName.length;
          }
        });
        getKassaLookupSource().forEach(function(item) {
          getKassaAliases(item).forEach(function(alias) {
            const aliasKey = normalizeKassaIdentity(alias);
            if (aliasKey && aliasKey.length >= 2 && target.indexOf(aliasKey) !== -1 && aliasKey.length > bestLength) {
              bestByName = item;
              bestLength = aliasKey.length;
            }
          });
        });
      }

      let bestByNumber = null;
      const numberRe = /\b\d{4,}\b/g;
      let match;
      while ((match = numberRe.exec(sourceText)) !== null) {
        const byNumber = findKassaByNumber(match[0]);
        if (byNumber) {
          bestByNumber = byNumber;
          break;
        }
      }

      if (bestByName) return bestByName;
      return bestByNumber;
    }

    function isOneMoreDepKassa(item) {
      const name = normalizeKassaIdentity(item && item.name);
      const fg = normalizeKassaIdentity(item && item.fg);
      return name.indexOf("onemoredep") !== -1 || fg.indexOf("onemoredep") !== -1 || ((name.indexOf("onemore") !== -1 || fg.indexOf("onemore") !== -1) && (name.indexOf("dep") !== -1 || fg.indexOf("dep") !== -1));
    }

    function isMbKassaKg(item) {
      const name = normalizeKassaIdentity(item && item.name);
      const fg = normalizeKassaIdentity(item && item.fg);
      return name.indexOf("mbkassakg") !== -1 || fg.indexOf("mbkassakg") !== -1;
    }

    function getKassaDisplayTypeCode(item) {
      return getKassaDisplayTypeCodes(item).join(" ");
    }

    function getKassaTypeLabel(type) {
      const codes = normalizeKassaTypeCodes(type);
      if (codes.length > 1) return codes.join(" ");
      const code = codes[0] || normalizeKassaTypeCode(type);
      if (code === "RC") return "Rucash";
      if (code === "AC") return "Аккаунтеры";
      return type || "";
    }

    function getKassaSearchTypeLabel(item) {
      const displayCodes = getKassaDisplayTypeCodes(item);
      const labels = displayCodes.map(function(displayCode) {
        if (displayCode === "OMD") return "OneMoreDep OMD";
        if (displayCode === "KG") return "MBKassa KG";
        return getKassaTypeLabel(displayCode);
      }).filter(Boolean);
      return labels.join(" ");
    }

    const KASSA_MANAGER_DISPLAY_NAMES = Object.freeze({
      "катя": "Катя",
      "богдан": "Богдан",
      "bogdan f": "Богдан",
      "bogdan_f": "Богдан",
      "настя": "Настя",
      "anastasiia k": "Настя",
      "anastasiia_k": "Настя",
      "лена": "Лена",
      "lena l": "Лена",
      "lena_l": "Лена",
      "данил": "Данил",
      "vlad": "Vlad",
      "максим": "Максим",
      "maksim s": "Максим",
      "maksim_s": "Максим",
      "алена": "Алена",
      "алёна": "Алена",
      "alena p": "Алена",
      "alena_p": "Алена",
      "artem_g": "Artem",
      "artem g": "Artem",
      "artem": "Artem"
    });

    function normalizeKassaManagerName(value) {
      return String(value || "").trim().replace(/_/g, " ").replace(/\s+/g, " ").toLowerCase();
    }

    function getKassaManagerDisplayName(item) {
      if (!item) return "";
      if (isOneMoreDepKassa(item) || isMbKassaKg(item)) return "Artem";
      const raw = String(item.manager || "").trim();
      if (!raw) return "";
      return KASSA_MANAGER_DISPLAY_NAMES[normalizeKassaManagerName(raw)] || raw;
    }

    function getKassaManagerColorKey(item) {
      const display = normalizeKassaManagerName(getKassaManagerDisplayName(item)).replace(/\s+/g, "-");
      if (display === "катя") return "katya";
      if (display === "богдан" || display === "bogdan-f") return "bogdan-f";
      if (display === "настя" || display === "anastasiia-k") return "anastasiia-k";
      if (display === "лена" || display === "lena-l") return "lena-l";
      if (display === "максим" || display === "maksim-s") return "maksim-s";
      if (display === "алена" || display === "alena-p") return "alena-p";
      return "";
    }

    function createKassaTypeTag(item) {
      const typeCodes = getKassaDisplayTypeCodes(item);
      if (!typeCodes.length) return null;
      const wrap = document.createElement("span");
      wrap.className = "kc-type-tags";
      typeCodes.forEach(function(typeCode) {
        const tag = document.createElement("span");
        tag.className = "kc-type-tag";
        tag.dataset.type = typeCode;
        if (typeCode !== "AC") {
          tag.textContent = typeCode;
          wrap.appendChild(tag);
          return;
        }
        const managerName = getKassaManagerDisplayName(item);
        const colorKey = getKassaManagerColorKey(item);
        if (!managerName) {
          tag.textContent = typeCode;
          wrap.appendChild(tag);
          return;
        }
        tag.classList.add("kc-type-tag-ac-manager");
        const managerEl = document.createElement("span");
        managerEl.className = "kc-manager-label";
        if (colorKey) managerEl.dataset.manager = colorKey;
        managerEl.textContent = managerName;
        const codeEl = document.createElement("span");
        codeEl.className = "kc-type-code";
        codeEl.textContent = typeCode;
        tag.appendChild(managerEl);
        tag.appendChild(codeEl);
        wrap.appendChild(tag);
      });
      return wrap;
    }

    function getKassaKey(item) {
      return [item && item.number ? item.number : "", item && item.name ? item.name : ""].join("::");
    }


    function applyRucashManagerRule(list) {
      (list || []).forEach(function(item) {
        if (!item) return;
        const codes = getKassaDisplayTypeCodes(item);
        const hasManager = !!String(item.manager || "").trim();
        if ((codes.indexOf("KG") !== -1 || codes.indexOf("OMD") !== -1) && !hasManager) {
          item.manager = "Artem";
          return;
        }
        if (codes.indexOf("RC") !== -1 && codes.indexOf("AC") === -1 && !hasManager) {
          item.manager = "Vlad";
        }
      });
      return list;
    }

    function updateKassaUnsyncBadge() {
      if (!kassaUnsyncBadge) return;
      kassaUnsyncBadge.hidden = false;
      kassaUnsyncBadge.classList.toggle("unsynced", !!kassaUnsynced && !kassaSyncing);
      kassaUnsyncBadge.classList.toggle("synced", !kassaUnsynced && !kassaSyncing);
      if (kassaSyncing) {
        kassaUnsyncBadge.classList.add("syncing");
        kassaUnsyncBadge.textContent = "синхронизация";
        kassaUnsyncBadge.title = "Синхронизация";
      } else if (kassaUnsynced) {
        kassaUnsyncBadge.classList.remove("syncing");
        kassaUnsyncBadge.textContent = "не синхронизировано";
        kassaUnsyncBadge.title = "Требуется синхронизация. Последняя синхронизация: " + getLastSyncDateText();
      } else {
        kassaUnsyncBadge.classList.remove("syncing");
        kassaUnsyncBadge.textContent = "синхронизировано";
        kassaUnsyncBadge.title = "Синхронизировано: " + getLastSyncDateText();
      }
    }

    function markKassaUnsynced() {
      kassaUnsynced = true;
      updateKassaUnsyncBadge();
    }

    function markDatabaseCardsUnsynced() {
      markKassaUnsynced();
    }

    function syncKassaDatabaseChanges() {
      if (!kassaUnsynced || kassaSyncing) return;
      kassaSyncing = true;
      applyRucashManagerRule(kassaData);
      applyRucashManagerRule(kassaArchive);
      applyRucashManagerRule(kassaArchive);
      applyRucashManagerRule(kassaData);
      kassaDatabaseVersion = "Версия базы " + formatKassaVersionDate();
      updateKassaDbVersionBadge(activeView === "kassa");
      if (kassaUnsyncBadge) {
        kassaUnsyncBadge.hidden = false;
        kassaUnsyncBadge.classList.add("syncing");
        kassaUnsyncBadge.textContent = "синхронизация";
      }
      animateThinLoadBar(kassaLoadBar);
      showToast("обновление данных", 1100);
      window.setTimeout(function() {
        kassaUnsynced = false;
        kassaSyncing = false;
        setLastSyncDateNow();
        updateKassaUnsyncBadge();
        renderKassaResults(getVisibleKassaList());
        if (currentKassaDetailsItem) showKassaDetails(currentKassaDetailsItem);
        downloadEditedHtmlCopy();
      }, 900);
    }

    function handleKassaUnsyncActivation(event) {
      if (event && event.type === "keydown" && event.key !== "Enter" && event.key !== " ") return;
      if (event) event.preventDefault();
      syncKassaDatabaseChanges();
    }

    function fadeApplyTheme(themeValue, withToast, duration) {
      const time = duration || 1800;
      document.body.classList.add("theme-transitioning", "theme-transitioning-to-abyss");
      const overlay = document.getElementById("themeFadeOverlay");
      if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
      window.requestAnimationFrame(function() {
        applyTheme(themeValue, withToast);
      });
      window.setTimeout(function() {
        document.body.classList.remove("theme-transitioning", "theme-transitioning-to-abyss");
      }, time + 140);
    }

    function normalizeArchivedKassaName(raw) {
      return String(raw || "")
        .replace(/^\s*(?:~~|<s>|<del>)/i, "")
        .replace(/(?:~~|<\/s>|<\/del>)\s*$/i, "")
        .trim();
    }

    function isArchivedKassaTxtLine(raw) {
      const value = String(raw || "").trim();
      return /^(?:~~.+~~|<s>.+<\/s>|<del>.+<\/del>)$/i.test(value);
    }

    function getKassaVersionShort() {
      return String(kassaDatabaseVersion || "")
        .replace(/^Версия\s+базы\s*/i, "")
        .trim();
    }

    function updateKassaDbVersionBadge(visible) {
      if (!kassaDbVersionBadge) return;
      kassaDbVersionBadge.textContent = getKassaVersionShort();
      kassaDbVersionBadge.hidden = !visible;
    }

    function updateKassaModeSwitch() {
      if (!kassaModeSwitch) return;
      const mode = ["all", "rucash", "account"].includes(kassaFilterMode) ? kassaFilterMode : "all";
      kassaModeSwitch.dataset.mode = mode;
      kassaModeSwitch.setAttribute("aria-label", "Список касс: " + (mode === "rucash" ? "Rucash" : mode === "account" ? "Аккаунт" : "Все"));
      kassaModeSwitch.removeAttribute("title");
      kassaModeSwitch.setAttribute("aria-checked", mode === "all" ? "false" : "true");
    }

    function setKassaFilterMode(mode) {
      kassaFilterMode = ["all", "rucash", "account"].includes(mode) ? mode : "all";
      localStorage.setItem(KASSA_MODE_KEY, kassaFilterMode);
      updateKassaModeSwitch();
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(getKassaEmptyDetailsText());
    }

    function cycleKassaFilterMode() {
      const order = ["all", "rucash", "account"];
      const index = order.indexOf(kassaFilterMode);
      setKassaFilterMode(order[(index + 1) % order.length]);
    }

    function matchesKassaMode(item) {
      if (kassaFilterMode === "rucash") return hasKassaTypeCode(item, "RC") || hasKassaTypeCode(item, "KG") || hasKassaTypeCode(item, "OMD");
      if (kassaFilterMode === "account") return hasKassaTypeCode(item, "AC");
      return true;
    }

    function matchesKassaSearch(item, query) {
      if (!query) return true;
      const aliasMatch = getKassaAliases(item).some(function(alias) {
        return fuzzyKassaMatch(alias, query) || fuzzyKassaMatch(normalizeKassaIdentity(alias), normalizeKassaIdentity(query));
      });
      return Object.keys(item).some(function(key) {
        if (["aliases", "altNames", "extraNames"].includes(key)) return false;
        return fuzzyKassaMatch(item[key], query);
      }) || aliasMatch || fuzzyKassaMatch(getKassaManagerDisplayName(item), query) || fuzzyKassaMatch(getKassaSearchTypeLabel(item), query) || fuzzyKassaMatch(getKassaDisplayTypeCode(item), query) || fuzzyKassaMatch(item.name.replace(/\s/g, ""), query.replace(/\s/g, ""));
    }

    function getVisibleKassaSource() {
      return kassaArchiveMode ? kassaArchive : kassaData;
    }

    function getVisibleKassaList() {
      const query = kassaSearch.value.toLowerCase().trim();
      return getVisibleKassaSource().filter(function(item) {
        return matchesKassaMode(item) && matchesKassaSearch(item, query);
      });
    }

    function getKassaEmptyDetailsText() {
      if (kassaRestoreMode) return "Режим восстановления: отметьте кассы слева";
      if (kassaDeleteMode) return "Режим удаления: отметьте кассы слева";
      if (kassaArchiveMode) return kassaArchive.length ? "Выберите кассу из архива" : "Архив пуст";
      return kassaData.length ? "Выберите кассу" : "Загрузите базу данных";
    }

    function normalizeKassaContacts(value) {
      if (Array.isArray(value)) return value.map(String).map(function(item) { return item.trim(); }).filter(Boolean);
      return String(value || "").split(/[\s,;]+/).map(function(item) { return item.trim(); }).filter(Boolean);
    }

    function createEmptyKassaDraft() {
      return {
        number: "",
        name: "",
        account: "",
        fg: "",
        type: "AC",
        manager: "",
        geo: "",
        currency: "",
        startDate: "",
        contacts: [],
        aliases: []
      };
    }

    function getKassaDuplicateFields(draft, ignoreItem) {
      const result = {};
      if (!draft) return result;
      const number = String(draft.number || "").trim();
      const fg = String(draft.fg || "").trim();
      const nameKey = normalizeKassaIdentity(draft.name);
      getKassaLookupSource().forEach(function(item) {
        if (!item || item === ignoreItem) return;
        if (number && String(item.number || "").trim() === number && !result.number) result.number = item;
        if (fg && String(item.fg || "").trim() === fg && !result.fg) result.fg = item;
        if (nameKey && normalizeKassaIdentity(item.name) === nameKey && !result.name) result.name = item;
      });
      return result;
    }

    function getKassaCreateDuplicate() {
      const fields = getKassaDuplicateFields(kassaCreateDraft, null);
      return fields.number || fields.name || fields.fg || null;
    }

    function hasKassaCreateDuplicate() {
      return Boolean(getKassaCreateDuplicate());
    }

    function getKassaDuplicateName(item) {
      return item ? [item.number, item.name].filter(Boolean).join(" ") : "";
    }

    function renderKassaCreatePreview() {
      if (!kassaResults) return;
      kassaResults.innerHTML = "";
      const panel = document.createElement("div");
      panel.className = "kc-create-panel";
      const hint = document.createElement("div");
      hint.className = "kc-create-hint";
      hint.textContent = "Поле ввода слева активно. Заполняйте карточку справа.";
      const textarea = document.createElement("textarea");
      textarea.readOnly = false;
      textarea.placeholder = "Поле для ввода. Позже здесь будет преобразователь.";
      textarea.value = (kassaCreateDraft && kassaCreateDraft.rawInput) || "";
      textarea.addEventListener("input", function() {
        if (kassaCreateDraft) kassaCreateDraft.rawInput = textarea.value;
      });
      panel.appendChild(hint);
      panel.appendChild(textarea);
      kassaResults.appendChild(panel);
    }

    function startKassaCreateMode() {
      kassaArchiveMode = false;
      kassaDeleteMode = false;
      kassaRestoreMode = false;
      kassaEditMode = true;
      kassaCreateMode = true;
      kassaCreateDraft = createEmptyKassaDraft();
      currentKassaDetailsItem = kassaCreateDraft;
      kassaAliasRevealKey = null;
      kassaAliasRevealItem = null;
      renderKassaCreatePreview();
      showKassaDetails(kassaCreateDraft);
    }

    function cancelKassaCreateMode() {
      kassaCreateMode = false;
      kassaCreateDraft = null;
      kassaEditMode = false;
      currentKassaDetailsItem = null;
      kassaAliasRevealKey = null;
      kassaAliasRevealItem = null;
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(getKassaEmptyDetailsText());
    }

    function showKassaOverwriteDialog(existingItem) {
      pendingKassaOverwriteItem = existingItem;
      let modal = document.getElementById("kassaOverwriteModal");
      if (!modal) {
        modal = document.createElement("div");
        modal.id = "kassaOverwriteModal";
        modal.className = "modal-backdrop";
        modal.hidden = true;
        modal.innerHTML = '<div class="database-modal kassa-overwrite-modal" role="dialog" aria-modal="true"><h2 id="kassaOverwriteTitle"></h2><p id="kassaOverwriteText"></p><div class="kassa-overwrite-actions"><button id="kassaOverwriteConfirmBtn" class="btn kassa-overwrite-confirm" type="button">✓</button><button id="kassaOverwriteCancelBtn" class="btn kassa-overwrite-cancel" type="button">X</button></div></div>';
        document.body.appendChild(modal);
        modal.addEventListener("click", function(event) {
          if (event.target === modal) closeKassaOverwriteDialog();
        });
        modal.querySelector("#kassaOverwriteCancelBtn").addEventListener("click", closeKassaOverwriteDialog);
        modal.querySelector("#kassaOverwriteConfirmBtn").addEventListener("click", function() {
          const existing = pendingKassaOverwriteItem;
          closeKassaOverwriteDialog();
          saveKassaCreateDraft(true, existing);
        });
      }
      const title = modal.querySelector("#kassaOverwriteTitle");
      const text = modal.querySelector("#kassaOverwriteText");
      const name = getKassaDuplicateName(existingItem) || "касса";
      if (title) title.textContent = "Касса существует";
      if (text) text.textContent = "Касса " + name + " существует, перезаписать кассу?";
      modal.hidden = false;
    }

    function closeKassaOverwriteDialog() {
      const modal = document.getElementById("kassaOverwriteModal");
      if (modal) modal.hidden = true;
      pendingKassaOverwriteItem = null;
    }

    function saveKassaCreateDraft(forceOverwrite, overwriteItem) {
      if (!kassaCreateMode || !kassaCreateDraft) return;
      if (!String(kassaCreateDraft.number || "").trim() || !String(kassaCreateDraft.name || "").trim()) {
        showToast("Укажите номер и название кассы", 1000);
        return;
      }
      const duplicate = overwriteItem || getKassaCreateDuplicate();
      if (duplicate && !forceOverwrite) {
        showKassaOverwriteDialog(duplicate);
        return;
      }
      const itemData = Object.assign({}, kassaCreateDraft, {
        contacts: normalizeKassaContacts(kassaCreateDraft.contacts),
        aliases: getKassaAliases(kassaCreateDraft)
      });
      if (forceOverwrite && duplicate) {
        Object.keys(duplicate).forEach(function(key) { delete duplicate[key]; });
        Object.assign(duplicate, itemData);
        currentKassaDetailsItem = duplicate;
      } else {
        kassaData.unshift(itemData);
        currentKassaDetailsItem = itemData;
      }
      applyRucashManagerRule(kassaData);
      applyDefaultKassaAliases(kassaData);
      kassaCreateMode = false;
      kassaCreateDraft = null;
      kassaEditMode = false;
      kassaAliasRevealKey = null;
      kassaAliasRevealItem = null;
      markKassaUnsynced();
      renderKassaResults(getVisibleKassaList());
      showKassaDetails(currentKassaDetailsItem);
      showToast(forceOverwrite ? "Касса перезаписана" : "Касса добавлена", 900);
    }

    function handleKassaNameRevealClick(item) {
      if (!item) return;
      window.clearTimeout(kassaNameClickTimer);
      kassaNameClickCount += 1;
      kassaNameClickTimer = window.setTimeout(function() { kassaNameClickCount = 0; }, 900);
      if (kassaNameClickCount >= 4) {
        kassaNameClickCount = 0;
        kassaAliasRevealKey = getKassaKey(item);
        kassaAliasRevealItem = item;
        showKassaDetails(item);
      }
    }

    function appendKassaControls() {
      const controls = document.createElement("div");
      controls.className = "kc-actions";

      if (kassaCreateMode) {
        const cancelButton = document.createElement("button");
        cancelButton.className = "btn kc-icon-btn kc-delete-btn";
        cancelButton.type = "button";
        cancelButton.textContent = "X";
        cancelButton.title = "Отменить создание кассы";
        cancelButton.addEventListener("click", cancelKassaCreateMode);

        const saveButton = document.createElement("button");
        saveButton.className = "btn kc-icon-btn kc-create-save-btn" + (hasKassaCreateDuplicate() ? " kc-save-duplicate" : "");
        saveButton.type = "button";
        saveButton.textContent = "✓";
        saveButton.title = hasKassaCreateDuplicate() ? "Сохранить с проверкой совпадения" : "Сохранить кассу";
        saveButton.addEventListener("click", function() { saveKassaCreateDraft(false); });

        controls.appendChild(saveButton);
        controls.appendChild(cancelButton);
        kassaDetails.appendChild(controls);
        return;
      }

      const archiveButton = document.createElement("button");
      archiveButton.className = "btn kc-archive-btn" + (kassaArchiveMode || kassaDeleteMode || kassaRestoreMode ? " primary" : "");
      archiveButton.type = "button";
      archiveButton.textContent = (kassaArchiveMode || kassaDeleteMode || kassaRestoreMode) ? "Отмена" : "Архив";
      archiveButton.addEventListener("click", function() {
        if (kassaRestoreMode) {
          setKassaRestoreMode(false);
          return;
        }
        if (kassaDeleteMode) {
          setKassaDeleteMode(false);
          return;
        }
        setKassaArchiveMode(!kassaArchiveMode);
      });

      const editButton = document.createElement("button");
      editButton.className = "btn kc-icon-btn kc-edit-btn" + (kassaEditMode ? " active" : "");
      editButton.type = "button";
      editButton.textContent = kassaEditMode ? "✓" : "✎";
      editButton.title = kassaEditMode ? "Сохранить и выйти из режима редактирования" : "Редактировать поля кассы";
      editButton.disabled = kassaDeleteMode || kassaRestoreMode || kassaArchiveMode || !currentKassaDetailsItem;
      editButton.addEventListener("click", function() {
        toggleKassaEditMode();
      });

      const actionButton = document.createElement("button");
      const archiveAction = kassaArchiveMode;
      actionButton.className = "btn kc-icon-btn " + (archiveAction ? "kc-restore-btn" : "kc-delete-btn") + ((archiveAction ? kassaRestoreMode : kassaDeleteMode) ? " active" : "");
      actionButton.type = "button";
      actionButton.textContent = archiveAction ? "↩" : "X";
      actionButton.title = archiveAction ? (kassaRestoreMode ? "Вернуть отмеченные кассы из архива" : "Отметить кассы для восстановления") : (kassaDeleteMode ? "Подтвердить удаление отмеченных касс" : "Отметить кассы для удаления");
      actionButton.addEventListener("click", function() {
        if (archiveAction) {
          if (!kassaRestoreMode) {
            setKassaRestoreMode(true);
            return;
          }
          confirmKassaRestore();
          return;
        }
        if (kassaArchiveMode) setKassaArchiveMode(false);
        if (!kassaDeleteMode) {
          setKassaDeleteMode(true);
          return;
        }
        confirmKassaDeletion();
      });

      controls.appendChild(archiveButton);
      controls.appendChild(editButton);
      controls.appendChild(actionButton);
      kassaDetails.appendChild(controls);
    }

    function setKassaEditMode(enabled) {
      kassaEditMode = Boolean(enabled) && Boolean(currentKassaDetailsItem);
      if (currentKassaDetailsItem) {
        showKassaDetails(currentKassaDetailsItem);
      } else {
        renderKassaEmptyState(getKassaEmptyDetailsText());
      }
    }

    function toggleKassaEditMode() {
      setKassaEditMode(!kassaEditMode);
    }

    function refreshKassaCreateSaveButton() {
      const button = kassaDetails ? kassaDetails.querySelector(".kc-create-save-btn") : null;
      if (!button) return;
      const duplicate = hasKassaCreateDuplicate();
      button.classList.toggle("kc-save-duplicate", duplicate);
      button.title = duplicate ? "Сохранить с проверкой совпадения" : "Сохранить кассу";
    }

    function updateKassaDuplicateFieldMarker(field, key, item) {
      if (!field || !kassaCreateMode) return;
      const duplicate = getKassaDuplicateFields(item, null)[key];
      field.classList.toggle("kc-field-duplicate", Boolean(duplicate));
      let note = field.querySelector(".kc-duplicate-note");
      if (duplicate) {
        if (!note) {
          note = document.createElement("div");
          note.className = "kc-duplicate-note";
          field.appendChild(note);
        }
        note.textContent = "Совпадение: " + getKassaDuplicateName(duplicate);
      } else if (note && note.parentNode) {
        note.parentNode.removeChild(note);
      }
      refreshKassaCreateSaveButton();
    }

    function updateKassaItemField(item, key, value) {
      if (!item || !key) return;
      if (key === "contacts") item[key] = normalizeKassaContacts(value);
      else if (key === "aliases") item[key] = normalizeKassaAliasList(value);
      else if (key === "type") item[key] = normalizeKassaTypeCodes(value).join(" ") || String(value == null ? "" : value);
      else item[key] = String(value == null ? "" : value);
      if (hasKassaTypeCode(item, "RC") && !hasKassaTypeCode(item, "AC") && !hasKassaTypeCode(item, "KG") && !hasKassaTypeCode(item, "OMD")) item.manager = "Vlad G";
      if (kassaCreateMode) {
        renderKassaCreatePreview();
        refreshKassaCreateSaveButton();
      } else {
        markKassaUnsynced();
      }
    }

    function setKassaDeleteMode(enabled) {
      if (enabled && kassaCreateMode) cancelKassaCreateMode();
      kassaDeleteMode = Boolean(enabled);
      if (kassaDeleteMode) {
        kassaEditMode = false;
        kassaRestoreMode = false;
        kassaRestoreSelection.clear();
      }
      if (!kassaDeleteMode) kassaDeleteSelection.clear();
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(getKassaEmptyDetailsText());
    }

    function setKassaRestoreMode(enabled) {
      if (enabled && kassaCreateMode) cancelKassaCreateMode();
      kassaRestoreMode = Boolean(enabled) && kassaArchiveMode;
      if (kassaRestoreMode) {
        kassaEditMode = false;
        kassaDeleteMode = false;
        kassaDeleteSelection.clear();
      }
      if (!kassaRestoreMode) kassaRestoreSelection.clear();
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(kassaRestoreSelection.size ? "Отмечено касс: " + kassaRestoreSelection.size : getKassaEmptyDetailsText());
    }

    function setKassaArchiveMode(enabled) {
      if (enabled && kassaCreateMode) cancelKassaCreateMode();
      const next = Boolean(enabled);
      if (next === kassaArchiveMode) return;
      kassaArchiveMode = next;
      kassaDeleteMode = false;
      kassaRestoreMode = false;
      kassaEditMode = false;
      currentKassaDetailsItem = null;
      kassaDeleteSelection.clear();
      kassaRestoreSelection.clear();
      if (kassaArchiveMode) {
        kassaArchivePreviousTheme = themeSelect ? themeSelect.value : null;
        if (typeof fadeApplyTheme === "function") fadeApplyTheme("black", false, 1500);
      } else if (kassaArchivePreviousTheme) {
        if (typeof applyTheme === "function") applyTheme(kassaArchivePreviousTheme, false);
        kassaArchivePreviousTheme = null;
      }
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(getKassaEmptyDetailsText());
    }

    function toggleKassaDeleteSelection(item) {
      const key = getKassaKey(item);
      if (kassaDeleteSelection.has(key)) {
        kassaDeleteSelection.delete(key);
      } else {
        kassaDeleteSelection.add(key);
      }
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(kassaDeleteSelection.size ? "Отмечено касс: " + kassaDeleteSelection.size : getKassaEmptyDetailsText());
    }

    function toggleKassaRestoreSelection(item) {
      const key = getKassaKey(item);
      if (kassaRestoreSelection.has(key)) {
        kassaRestoreSelection.delete(key);
      } else {
        kassaRestoreSelection.add(key);
      }
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(kassaRestoreSelection.size ? "Отмечено касс: " + kassaRestoreSelection.size : getKassaEmptyDetailsText());
    }

    function confirmKassaRestore() {
      if (!kassaRestoreSelection.size) {
        showToast("Отметьте кассы слева", 900);
        return;
      }
      const selected = kassaArchive.filter(function(item) {
        return kassaRestoreSelection.has(getKassaKey(item));
      });
      const names = selected.map(function(item) {
        return item.name;
      }).join(", ");
      const confirmed = window.confirm("Вернуть кассы из архива?\n" + names);
      if (!confirmed) return;
      restoreKassas(selected);
    }

    function restoreKassas(items) {
      const selectedKeys = new Set(items.map(getKassaKey));
      const activeKeys = new Set(kassaData.map(getKassaKey));
      items.forEach(function(item) {
        const key = getKassaKey(item);
        if (!activeKeys.has(key)) {
          const restored = Object.assign({}, item);
          delete restored.archivedAt;
          kassaData.push(restored);
        }
      });
      kassaArchive = kassaArchive.filter(function(item) {
        return !selectedKeys.has(getKassaKey(item));
      });
      kassaRestoreSelection.clear();
      kassaRestoreMode = false;
      kassaDatabaseVersion = "Версия базы " + formatKassaVersionDate();
      updateKassaDbVersionBadge(activeView === "kassa");
      animateThinLoadBar(kassaLoadBar);
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState("Кассы восстановлены из архива");
      showToast("Кассы восстановлены из архива", 900);
      markKassaUnsynced();
    }

    function confirmKassaDeletion() {
      if (!kassaDeleteSelection.size) {
        showToast("Отметьте кассы слева", 900);
        return;
      }
      const selected = kassaData.filter(function(item) {
        return kassaDeleteSelection.has(getKassaKey(item));
      });
      const names = selected.map(function(item) {
        return item.name;
      }).join(", ");
      const confirmed = window.confirm("Вы точно хотите удалить кассы?\n" + names);
      if (!confirmed) return;
      archiveKassas(selected);
    }

    function archiveKassas(items) {
      const selectedKeys = new Set(items.map(getKassaKey));
      const archiveKeys = new Set(kassaArchive.map(getKassaKey));
      items.forEach(function(item) {
        if (!archiveKeys.has(getKassaKey(item))) {
          kassaArchive.push(Object.assign({}, item, { archivedAt: new Date().toISOString() }));
        }
      });
      kassaData = kassaData.filter(function(item) {
        return !selectedKeys.has(getKassaKey(item));
      });
      kassaDeleteSelection.clear();
      kassaDeleteMode = false;
      kassaDatabaseVersion = "Версия базы " + formatKassaVersionDate();
      updateKassaDbVersionBadge(activeView === "kassa");
      animateThinLoadBar(kassaLoadBar);
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState("Кассы перенесены в архив");
      showToast("Кассы перенесены в архив", 900);
      markKassaUnsynced();
    }

    const MELBET_ACCOUNT_WORK_SHEETS = new Set(["Алена", "Катя", "Богдан", "Настя", "Лена", "Максим"]);
    const MELBET_ACCOUNT_SKIP_SHEET_PATTERNS = ["промокод", "промодлякассиров", "передач" ];
    const MELBET_MANAGER_NAMES = { алена:"Алена", катя:"Катя", богдан:"Богдан", настя:"Настя", лена:"Лена", максим:"Максим" };

    function parseKassaTxtLine(line) {
      const raw = String(line || "").trim();
      if (!raw) return null;
      if (isArchivedKassaTxtLine(raw)) {
        return { number: "", name: normalizeArchivedKassaName(raw), account: "", fg: "", type: "", manager: "", geo: "", currency: "", contacts: [], startDate: "", archived: true };
      }
      const firstSpace = raw.search(/\s/);
      const number = firstSpace === -1 ? raw : raw.slice(0, firstSpace).trim();
      const rest = firstSpace === -1 ? "" : raw.slice(firstSpace).trim();
      const dividerIndex = rest.indexOf("|");
      const name = (dividerIndex === -1 ? rest : rest.slice(0, dividerIndex)).trim();
      const tail = dividerIndex === -1 ? "" : rest.slice(dividerIndex + 1).trim();
      const extra = tail.split(/\s+/).filter(Boolean);
      const fg = extra.shift() || "";
      const typeTokens = [];
      while (extra.length && isKassaTypeField(extra[0])) typeTokens.push(extra.shift());
      const type = normalizeKassaTypeCodes(typeTokens.join(" ")).join(" ");
      const manager = extra.shift() || "";
      const geo = extra.shift() || "";
      const currency = extra.shift() || "";
      return normalizeKassaRow([number, name, type || "AC", manager, fg, [geo, currency].filter(Boolean).join(" "), extra.join(" ")]);
    }

    function normalizeKassaRow(row) {
      const values = Array.isArray(row) ? row.map(function(value) {
        return String(value == null ? "" : value).trim();
      }) : [];
      const cleanLayout = values.length >= 7 && isKassaTypeField(values[2]);
      if (cleanLayout) {
        const structure = parseKassaStructure(values[5] || "");
        return {
          number: values[0] || "",
          name: values[1] || "",
          account: "",
          fg: values[4] || "",
          type: normalizeKassaTypeCodes(values[2]).join(" ") || values[2] || "",
          manager: values[3] || "",
          geo: structure.geo || values[5] || "",
          currency: structure.currency || "",
          contacts: normalizeKassaContacts(values[6] || ""),
          startDate: values[7] || ""
        };
      }
      const extendedLayout = values.length >= 9 && isKassaTypeField(values[5]);
      return {
        number: values[0] || "",
        name: values[1] || "",
        account: values[2] || "",
        fg: extendedLayout ? values[3] || "" : values[3] || "",
        type: extendedLayout ? normalizeKassaTypeCodes(values[5]).join(" ") || values[5] || "" : normalizeKassaTypeCodes(values[4]).join(" ") || values[4] || "",
        manager: extendedLayout ? values[6] || "" : values[5] || "",
        geo: extendedLayout ? values[7] || "" : values[6] || "",
        currency: extendedLayout ? values[8] || "" : values[7] || "",
        contacts: normalizeKassaContacts(extendedLayout ? values[9] || "" : values[8] || ""),
        startDate: extendedLayout ? values[10] || "" : values[9] || ""
      };
    }

    function parseCsvRows(text) {
      const rows = [];
      let row = [];
      let value = "";
      let quoted = false;
      const source = String(text || "");

      for (let index = 0; index < source.length; index += 1) {
        const char = source[index];
        const next = source[index + 1];
        if (char === '"' && quoted && next === '"') {
          value += char;
          index += 1;
        } else if (char === '"') {
          quoted = !quoted;
        } else if ((char === "," || char === ";") && !quoted) {
          row.push(value);
          value = "";
        } else if ((char === "\n" || char === "\r") && !quoted) {
          if (char === "\r" && next === "\n") index += 1;
          row.push(value);
          if (row.some(function(cell) { return String(cell).trim(); })) rows.push(row);
          row = [];
          value = "";
        } else {
          value += char;
        }
      }

      row.push(value);
      if (row.some(function(cell) { return String(cell).trim(); })) rows.push(row);
      return rows;
    }

    function normalizeMelbetHeader(value) {
      return String(value || "").toLowerCase().replace(/ё/g, "е").replace(/[^a-zа-я0-9]+/g, "");
    }

    function isMelbetSkipSheet(sheetName) {
      const normalized = normalizeMelbetHeader(sheetName);
      return MELBET_ACCOUNT_SKIP_SHEET_PATTERNS.some(function(pattern) {
        return normalized.indexOf(pattern) !== -1;
      });
    }

    function findMelbetColumn(headers, names) {
      const normalized = headers.map(normalizeMelbetHeader);
      for (const name of names) {
        const needle = normalizeMelbetHeader(name);
        const index = normalized.findIndex(function(value) { return value.indexOf(needle) !== -1; });
        if (index !== -1) return index;
      }
      return -1;
    }

    function findMelbetExactColumn(headers, names) {
      const normalized = headers.map(normalizeMelbetHeader);
      for (const name of names) {
        const needle = normalizeMelbetHeader(name);
        const index = normalized.findIndex(function(value) { return value === needle; });
        if (index !== -1) return index;
      }
      return -1;
    }

    function normalizeMelbetManager(value) {
      const key = normalizeMelbetHeader(value);
      return MELBET_MANAGER_NAMES[key] || String(value || "").trim();
    }

    function isKassaHeaderRow(row) {
      const first = String(row && row[0] || "").trim().toLowerCase();
      const second = String(row && row[1] || "").trim().toLowerCase();
      return (first.includes("номер") || first === "id") && (second.includes("название") || second.includes("касса"));
    }

    function rowsToKassaData(rows) {
      return rows
        .filter(function(row) { return !isKassaHeaderRow(row); })
        .map(normalizeKassaRow)
        .filter(function(item) {
          return item.number && item.name;
        });
    }

    function normalizeKassaContacts(value) {
      if (Array.isArray(value)) return value.map(function(contact) { return String(contact || "").trim(); }).filter(Boolean);
      return extractKassaContacts([value]);
    }

    function addUniqueKassaContact(list, seen, value) {
      const contact = String(value || "").replace(/\s+/g, " ").trim().replace(/[.,;\])}]+$/g, "");
      if (!contact || contact === "-" || contact === "—") return;
      const key = contact.toLowerCase().replace(/\/$/, "");
      if (seen.has(key)) return;
      seen.add(key);
      list.push(contact);
    }

    function extractKassaContacts(values) {
      const list = [];
      const seen = new Set();
      (Array.isArray(values) ? values : [values]).forEach(function(value) {
        const text = String(value || "");
        if (!text.trim()) return;
        Array.from(text.matchAll(/(?:https?:\/\/)?(?:t\.me|telegram\.me)\/[A-Za-z0-9_+.\/-]+/gi)).forEach(function(match) {
          addUniqueKassaContact(list, seen, match[0]);
        });
        Array.from(text.matchAll(/@[A-Za-z0-9_]{3,}/g)).forEach(function(match) {
          addUniqueKassaContact(list, seen, match[0]);
        });
        Array.from(text.matchAll(/\+\d[\d\s()\-]{8,}\d/g)).forEach(function(match) {
          addUniqueKassaContact(list, seen, match[0].replace(/\s+/g, ""));
        });
        Array.from(text.matchAll(/\b(?:id|редди|reddy)\s*[:№#-]?\s*(\d{6,})\b/gi)).forEach(function(match) {
          addUniqueKassaContact(list, seen, match[1]);
        });
        Array.from(text.matchAll(/\b\d{10,13}\b/g)).forEach(function(match) {
          addUniqueKassaContact(list, seen, match[0]);
        });
        if (/^\s*\d{6,}\s*$/.test(text)) addUniqueKassaContact(list, seen, text.trim());
      });
      return list;
    }

    function parseKassaStructure(value) {
      const source = String(value || "").trim();
      const upper = source.toUpperCase();
      const currencyMatch = upper.match(/\b(RUB|UZS|KGS|TJS|KZT|TMTM|TMT|AZN|MDL|TRY|USD|EUR)\b/);
      const currency = currencyMatch ? currencyMatch[1] : "";
      const lower = source.toLowerCase().replace(/ё/g, "е");
      const geoRules = [
        [/\b(россия|рф|russia|ru)\b/i, "RU"],
        [/\b(узбекистан|узбек|узб|uz)\b/i, "UZ"],
        [/\b(кыргызстан|киргизия|кыргыз|kg)\b/i, "KG"],
        [/\b(таджикистан|таджик|tj)\b/i, "TJ"],
        [/\b(казахстан|kz)\b/i, "KZ"],
        [/\b(туркменистан|туркмения|туркмен|tm)\b/i, "TM"],
        [/\b(азербайджан|az)\b/i, "AZ"],
        [/\b(молдова|md)\b/i, "MD"],
        [/\b(турция|tr)\b/i, "TR"]
      ];
      let geo = "";
      geoRules.some(function(rule) {
        if (rule[0].test(lower)) {
          geo = rule[1];
          return true;
        }
        return false;
      });
      if (!geo) {
        const byCurrency = { RUB:"RU", UZS:"UZ", KGS:"KG", TJS:"TJ", KZT:"KZ", TMT:"TM", TMTM:"TM", AZN:"AZ", MDL:"MD", TRY:"TR" };
        geo = byCurrency[currency] || "";
      }
      return { geo: geo, currency: currency };
    }

    function formatKassaExcelDate(value) {
      if (value instanceof Date && !Number.isNaN(value.getTime())) {
        const day = String(value.getDate()).padStart(2, "0");
        const month = String(value.getMonth() + 1).padStart(2, "0");
        return [day, month, value.getFullYear()].join(".");
      }
      const source = String(value || "").trim();
      if (!source) return "";
      if (/\d{1,2}[./-]\d{1,2}[./-]\d{2,4}/.test(source)) return source;
      const serial = Number(source);
      if (Number.isFinite(serial) && serial > 20000 && serial < 60000) {
        const date = new Date(Date.UTC(1899, 11, 30));
        date.setUTCDate(date.getUTCDate() + Math.floor(serial));
        const day = String(date.getUTCDate()).padStart(2, "0");
        const month = String(date.getUTCMonth() + 1).padStart(2, "0");
        return [day, month, date.getUTCFullYear()].join(".");
      }
      return source;
    }


    function normalizeKassaBotManager(value) {
      const raw = String(value || "").trim();
      if (!raw) return "";
      const normalized = raw.toLowerCase().replace(/ё/g, "е").trim();
      const simplified = normalized.replace(/^ак\.?\s*мен\.?\s*-?\s*/i, "").trim();
      const map = {
        "катя": "Катя",
        "настя": "Настя",
        "анастасия": "Настя",
        "лена": "Лена",
        "богдан": "Богдан",
        "vlad": "Vlad",
        "влад": "Vlad",
        "данил": "Данил",
        "данила": "Данил",
        "максим": "Максим",
        "max": "Максим"
      };
      return map[normalized] || map[simplified] || raw;
    }

    function getKassaBotCurrencyByGeo(geo) {
      return { RU:"RUB", TJ:"TJS", KG:"KGS", AZ:"AZN", UZ:"UZS", KZ:"KZT", TM:"TMT", MD:"MDL", TR:"TRY" }[geo] || "";
    }

    function findKassaBotColumn(headers, names, exact) {
      const normalizedHeaders = (headers || []).map(normalizeMelbetHeader);
      const targets = (names || []).map(normalizeMelbetHeader);
      for (let index = 0; index < normalizedHeaders.length; index += 1) {
        const header = normalizedHeaders[index];
        if (!header) continue;
        const matched = targets.some(function(target) {
          return exact ? header === target : header.indexOf(target) !== -1;
        });
        if (matched) return index;
      }
      return -1;
    }

    function getKassaBotPrimaryLayout(rows) {
      const limit = Math.min((rows || []).length, 12);
      for (let rowIndex = 0; rowIndex < limit; rowIndex += 1) {
        const headers = rows[rowIndex] || [];
        const number = findKassaBotColumn(headers, ["Касса"], true);
        const name = findKassaBotColumn(headers, ["Название кассы"], false);
        if (number === -1 || name === -1) continue;
        const contacts = [];
        ["Контактные данные", "ТГ бот", "Канал в тг"].forEach(function(label) {
          const index = findKassaBotColumn(headers, [label], false);
          if (index !== -1 && contacts.indexOf(index) === -1) contacts.push(index);
        });
        return {
          headerIndex: rowIndex,
          headers: headers,
          columns: {
            number: number,
            name: name,
            fg: findKassaBotColumn(headers, ["номер ФГ"], false),
            structure: findKassaBotColumn(headers, ["Структура"], true),
            startDate: findKassaBotColumn(headers, ["дата начала работы", "дата начала"], false),
            manager: findKassaBotColumn(headers, ["Менеджер"], true),
            city: findKassaBotColumn(headers, ["Город"], true),
            cashierTgId: findKassaBotColumn(headers, ["ID TG"], true),
            contacts: contacts
          }
        };
      }
      return null;
    }

    function getKassaBotTechnicalLayout(rows) {
      const limit = Math.min((rows || []).length, 12);
      for (let rowIndex = 0; rowIndex < limit; rowIndex += 1) {
        const headers = rows[rowIndex] || [];
        const cashName = findKassaBotColumn(headers, ["cash_name"], true);
        if (cashName === -1) continue;
        return {
          headerIndex: rowIndex,
          columns: {
            cashName: cashName,
            cashWork: findKassaBotColumn(headers, ["cash_work_tg_account"], true),
            cashGroup: findKassaBotColumn(headers, ["cash_group"], true),
            city: findKassaBotColumn(headers, ["cash_city"], true),
            cashierTgId: findKassaBotColumn(headers, ["cashier_tg_id"], true),
            managerName: findKassaBotColumn(headers, ["manager_name"], true),
            managerWork: findKassaBotColumn(headers, ["manager_work_tg_account"], true),
            managerTgId: findKassaBotColumn(headers, ["manager_tg_id"], true)
          }
        };
      }
      return null;
    }

    function isKassaBotWorkbook(workbook) {
      const names = workbook && Array.isArray(workbook.SheetNames) ? workbook.SheetNames : [];
      let hasPrimary = false;
      let hasTechnical = false;
      names.forEach(function(sheetName) {
        const rows = getWorkbookRows(workbook, sheetName);
        if (!hasPrimary && getKassaBotPrimaryLayout(rows)) hasPrimary = true;
        if (!hasTechnical && getKassaBotTechnicalLayout(rows)) hasTechnical = true;
      });
      return hasPrimary && hasTechnical;
    }

    function getKassaBotRowContacts(row, primaryLayout, technicalLayout) {
      const values = [];
      const excluded = new Set();
      if (technicalLayout && technicalLayout.columns) {
        [technicalLayout.columns.managerWork, technicalLayout.columns.managerTgId].forEach(function(index) {
          if (index !== -1) excluded.add(index);
        });
      }
      if (primaryLayout && primaryLayout.columns) {
        (primaryLayout.columns.contacts || []).forEach(function(index) {
          if (index !== -1) values.push(row[index]);
        });
        if (primaryLayout.columns.cashierTgId !== -1) values.push(row[primaryLayout.columns.cashierTgId]);
      }
      (row || []).forEach(function(value, index) {
        if (excluded.has(index)) return;
        const source = String(value || "").trim();
        if (!source) return;
        if (/@[A-Za-z0-9_]{3,}/.test(source) || /(?:t\.me|telegram\.me)\//i.test(source)) values.push(source);
      });
      return extractKassaContacts(values);
    }

    function makeKassaBotPrimaryItem(row, primaryLayout, technicalLayout) {
      const columns = primaryLayout.columns;
      const number = String(row[columns.number] || "").trim().replace(/\.0$/, "");
      const name = String(row[columns.name] || "").trim();
      if (!/^\d{4,}$/.test(number) || !name) return null;
      const manager = columns.manager !== -1 ? normalizeKassaBotManager(row[columns.manager]) : "";
      const structure = columns.structure !== -1 ? parseKassaStructure(row[columns.structure]) : { geo:"", currency:"" };
      const city = columns.city !== -1 ? String(row[columns.city] || "").trim() : "";
      const fg = columns.fg !== -1 ? String(row[columns.fg] || "").trim().replace(/\.0$/, "") : "";
      const contacts = getKassaBotRowContacts(row, primaryLayout, technicalLayout);
      return {
        number: number,
        name: name,
        account: "",
        fg: fg,
        type: normalizeKassaManagerName(manager) === "vlad" ? "RC" : "AC",
        manager: manager,
        geo: structure.geo || "",
        currency: structure.currency || getKassaBotCurrencyByGeo(structure.geo || ""),
        contacts: contacts,
        city: city,
        startDate: columns.startDate !== -1 ? formatKassaExcelDate(row[columns.startDate] || "") : ""
      };
    }

    function makeKassaBotTechnicalItem(row, technicalLayout) {
      const columns = technicalLayout.columns;
      const name = String(row[columns.cashName] || "").trim();
      if (!name || normalizeMelbetHeader(name) === "cashname") return null;
      const contactValues = [];
      [columns.cashWork, columns.cashGroup, columns.cashierTgId].forEach(function(index) {
        if (index !== -1) contactValues.push(row[index]);
      });
      return {
        name: name,
        city: columns.city !== -1 ? String(row[columns.city] || "").trim() : "",
        contacts: extractKassaContacts(contactValues)
      };
    }

    function mergeKassaBotItems(items) {
      const result = [];
      const indexByKey = new Map();
      (items || []).forEach(function(item) {
        if (!item) return;
        const key = String(item.number || "").trim() + "::" + normalizeKassaIdentity(item.name);
        if (!indexByKey.has(key)) {
          indexByKey.set(key, result.length);
          result.push(item);
          return;
        }
        const current = result[indexByKey.get(key)];
        const contacts = normalizeKassaContacts(current.contacts);
        normalizeKassaContacts(item.contacts).forEach(function(contact) {
          if (contacts.indexOf(contact) === -1) contacts.push(contact);
        });
        current.contacts = contacts;
        ["manager", "geo", "currency", "city", "fg", "startDate"].forEach(function(field) {
          if (!current[field] && item[field]) current[field] = item[field];
        });
      });

      const queen = result.find(function(item) {
        return String(item.number || "") === "1435682" && normalizeKassaIdentity(item.name) === "queencash";
      });
      const amunIndex = result.findIndex(function(item) {
        return String(item.number || "") === "1435682" && normalizeKassaIdentity(item.name) === "amunpay";
      });
      if (queen && amunIndex !== -1) {
        const amun = result[amunIndex];
        addDefaultAlias(queen, ["Amun Pay"]);
        const contacts = normalizeKassaContacts(queen.contacts);
        normalizeKassaContacts(amun.contacts).forEach(function(contact) {
          if (contacts.indexOf(contact) === -1) contacts.push(contact);
        });
        queen.contacts = contacts;
        result.splice(amunIndex, 1);
      }
      return result;
    }

    function readKassaBotWorkbook(workbook) {
      const primaryItems = [];
      const technicalItems = [];
      (workbook.SheetNames || []).forEach(function(sheetName) {
        const rows = getWorkbookRows(workbook, sheetName);
        if (!rows.length) return;
        const primaryLayout = getKassaBotPrimaryLayout(rows);
        const technicalLayout = getKassaBotTechnicalLayout(rows);
        if (primaryLayout) {
          rows.slice(primaryLayout.headerIndex + 1).forEach(function(row) {
            const item = makeKassaBotPrimaryItem(row, primaryLayout, technicalLayout);
            if (item) primaryItems.push(item);
          });
        }
        if (technicalLayout) {
          rows.slice(technicalLayout.headerIndex + 1).forEach(function(row) {
            const item = makeKassaBotTechnicalItem(row, technicalLayout);
            if (item) technicalItems.push(item);
          });
        }
      });

      const result = mergeKassaBotItems(primaryItems);
      const byName = new Map();
      result.forEach(function(item) {
        const key = normalizeKassaIdentity(item.name);
        if (!byName.has(key)) byName.set(key, []);
        byName.get(key).push(item);
      });
      technicalItems.forEach(function(meta) {
        const matches = byName.get(normalizeKassaIdentity(meta.name)) || [];
        matches.forEach(function(item) {
          if (!item.city && meta.city) item.city = meta.city;
          const contacts = normalizeKassaContacts(item.contacts);
          normalizeKassaContacts(meta.contacts).forEach(function(contact) {
            if (contacts.indexOf(contact) === -1) contacts.push(contact);
          });
          item.contacts = contacts;
        });
      });
      return { kind: "kassaBot", rows: result };
    }

    function makeArchivedKassaNameOnly(name) {
      return {
        number: "",
        name: String(name || "").trim(),
        account: "",
        fg: "",
        type: "",
        manager: "",
        geo: "",
        currency: "",
        contacts: [],
        startDate: "",
        archivedAt: new Date().toISOString()
      };
    }

    function applyKassaBotImport(imported) {
      const nextRows = mergeKassaBotItems(Array.isArray(imported && imported.rows) ? imported.rows : []);
      const activeNames = new Set();
      nextRows.forEach(function(item) {
        const main = normalizeKassaIdentity(item && item.name);
        if (main) activeNames.add(main);
        getKassaAliases(item).forEach(function(alias) {
          const key = normalizeKassaIdentity(alias);
          if (key) activeNames.add(key);
        });
      });

      const nextArchive = [];
      const archivedNames = new Set();
      (kassaData || []).concat(kassaArchive || []).forEach(function(item) {
        const name = String(item && item.name || "").trim();
        const key = normalizeKassaIdentity(name);
        if (!key || activeNames.has(key) || archivedNames.has(key)) return;
        archivedNames.add(key);
        nextArchive.push(makeArchivedKassaNameOnly(name));
      });

      kassaData = nextRows;
      kassaArchive = nextArchive;
      currentKassaDetailsItem = null;
      applyRucashManagerRule(kassaData);
      applyDefaultKassaAliases(kassaData);
      finishKassaDatabaseLoad();
    }

    function isMelbetAccountWorkbook(workbook) {
      const names = workbook && Array.isArray(workbook.SheetNames) ? workbook.SheetNames : [];
      const hasDeletedSheet = names.some(function(name) { return normalizeMelbetHeader(name).indexOf("удален") !== -1; });
      const hasAccountLikeSheet = names.some(function(name) {
        if (isMelbetSkipSheet(name) || normalizeMelbetHeader(name).indexOf("удален") !== -1) return false;
        const rows = getWorkbookRows(workbook, name);
        const headers = rows[0] || [];
        return findMelbetColumn(headers, ["касса"]) !== -1 && findMelbetColumn(headers, ["название кассы"]) !== -1;
      });
      return hasDeletedSheet && hasAccountLikeSheet;
    }

    function getWorkbookRows(workbook, sheetName) {
      const sheet = workbook.Sheets[sheetName];
      if (!sheet) return [];
      return XLSX.utils.sheet_to_json(sheet, { header: 1, raw: false, defval: "" });
    }

    function normalizeMelbetKassaRow(row, columns, manager) {
      const number = String(row[columns.number] || "").trim().replace(/\.0$/, "");
      const name = String(row[columns.name] || "").trim();
      if (!/^\d{4,}$/.test(number) || !name) return null;
      const fg = String(row[columns.fg] || "").trim().replace(/\.0$/, "");
      const structure = parseKassaStructure(row[columns.structure] || "");
      const contacts = extractKassaContacts(columns.contacts.map(function(index) { return row[index] || ""; }));
      return {
        number: number,
        name: name,
        account: "",
        fg: fg,
        type: "AC",
        manager: manager,
        geo: structure.geo,
        currency: structure.currency,
        startDate: formatKassaExcelDate(row[columns.startDate] || ""),
        contacts: contacts
      };
    }

    function readMelbetAccountWorkbook(workbook) {
      const activeRows = [];
      const archiveRows = [];
      workbook.SheetNames.forEach(function(sheetName) {
        if (isMelbetSkipSheet(sheetName)) return;
        const normalizedSheet = normalizeMelbetHeader(sheetName);
        const isDeletedSheet = normalizedSheet.indexOf("удален") !== -1;
        // Account sheets are detected by headers; deleted sheets are sent to archive.
        const rows = getWorkbookRows(workbook, sheetName);
        if (!rows.length) return;
        const headers = rows[0] || [];
        const columns = {
          number: findMelbetColumn(headers, ["касса"]),
          name: findMelbetColumn(headers, ["название кассы"]),
          fg: findMelbetColumn(headers, ["номер фг"]),
          structure: findMelbetColumn(headers, ["структура"]),
          startDate: findMelbetColumn(headers, ["дата начала работы", "дата начала"]),
          manager: isDeletedSheet ? findMelbetExactColumn(headers, ["менеджер"]) : -1,
          contacts: []
        };
        ["контактные данные", "тг бот", "канал в тг"].forEach(function(name) {
          const index = findMelbetColumn(headers, [name]);
          if (index !== -1 && !columns.contacts.includes(index)) columns.contacts.push(index);
        });
        if (columns.number === -1 || columns.name === -1) return;
        let section = isDeletedSheet ? "archive" : "active";
        rows.slice(1).forEach(function(row) {
          const joined = normalizeMelbetHeader(row.join(" "));
          const rowNumber = String(row[columns.number] || "").trim();
          const rowName = String(row[columns.name] || "").trim();
          const isMarkerRow = !rowNumber && !rowName;
          if (isMarkerRow && joined.indexOf("неактивные") !== -1 && joined.indexOf("удален") !== -1) {
            section = "archive";
            return;
          }
          if (isMarkerRow && joined.indexOf("активные") !== -1 && joined.indexOf("неактивные") === -1) {
            section = "active";
            return;
          }
          const manager = isDeletedSheet ? normalizeMelbetManager(row[columns.manager] || "") : sheetName;
          const item = normalizeMelbetKassaRow(row, columns, manager);
          if (!item) return;
          if (section === "archive") archiveRows.push(item);
          else activeRows.push(item);
        });
      });
      return { kind: "melbet", rows: dedupeKassaByNumber(activeRows), archive: dedupeKassaByNumber(archiveRows) };
    }

    function dedupeKassaByNumber(rows) {
      const map = new Map();
      (rows || []).forEach(function(item) {
        if (item && item.number) map.set(item.number, item);
      });
      return Array.from(map.values());
    }

    function isProtectedActiveAcKassa(item) {
      const name = normalizeKassaIdentity(item && item.name);
      const fg = normalizeKassaIdentity(item && item.fg);
      const combo = name + " " + fg;
      return isOneMoreDepKassa(item) || isMbKassaKg(item) || combo.indexOf("goldpay") !== -1 || combo.indexOf("vitalikcash") !== -1 || combo.indexOf("vitalik") !== -1;
    }

    function getKassaNumberKey(item) {
      return String(item && item.number || "").trim();
    }

    function getKassaArchiveKey(item) {
      return [getKassaNumberKey(item), normalizeKassaIdentity(item && item.name)].join("::");
    }

    function applyMelbetKassaImport(imported) {
      const activeRows = Array.isArray(imported && imported.rows) ? imported.rows : [];
      const archiveRows = Array.isArray(imported && imported.archive) ? imported.archive : [];
      const activeByNumber = new Map();
      const archiveByNumber = new Map();
      const archiveMap = new Map();

      kassaData.forEach(function(item) {
        if (normalizeKassaTypeCode(item && item.type) === "AC" && getKassaNumberKey(item)) {
          if (!activeByNumber.has(getKassaNumberKey(item))) activeByNumber.set(getKassaNumberKey(item), item);
        }
      });
      kassaArchive.forEach(function(item) {
        archiveMap.set(getKassaArchiveKey(item), item);
        if (normalizeKassaTypeCode(item && item.type) === "AC" && getKassaNumberKey(item)) {
          if (!archiveByNumber.has(getKassaNumberKey(item))) archiveByNumber.set(getKassaNumberKey(item), item);
        }
      });

      const importedActiveByNumber = new Map();
      const importedArchiveByNumber = new Map();
      activeRows.forEach(function(item) {
        if (getKassaNumberKey(item)) importedActiveByNumber.set(getKassaNumberKey(item), item);
      });
      archiveRows.forEach(function(item) {
        if (getKassaNumberKey(item)) importedArchiveByNumber.set(getKassaNumberKey(item), item);
      });

      const deletedNumbers = new Set(Array.from(importedArchiveByNumber.keys()));
      const nextActive = [];
      let addedCount = 0;
      let restoredCount = 0;
      let archivedCount = 0;

      kassaData.forEach(function(item) {
        const number = getKassaNumberKey(item);
        if (normalizeKassaTypeCode(item && item.type) === "AC" && deletedNumbers.has(number)) {
          const archived = Object.assign({}, item, { archivedAt: item.archivedAt || new Date().toISOString() });
          archiveMap.set(getKassaArchiveKey(archived), archived);
          archivedCount += 1;
        } else {
          nextActive.push(item);
        }
      });

      const nextActiveAcNumbers = new Set(nextActive.filter(function(item) {
        return normalizeKassaTypeCode(item && item.type) === "AC";
      }).map(getKassaNumberKey).filter(Boolean));

      importedArchiveByNumber.forEach(function(item, number) {
        if (nextActiveAcNumbers.has(number)) return;
        if (!archiveByNumber.has(number)) {
          const archived = Object.assign({}, item, { archivedAt: item.archivedAt || new Date().toISOString() });
          archiveMap.set(getKassaArchiveKey(archived), archived);
        }
      });

      importedActiveByNumber.forEach(function(item, number) {
        if (deletedNumbers.has(number)) return;
        if (nextActiveAcNumbers.has(number)) return;
        const archivedExisting = archiveByNumber.get(number);
        if (archivedExisting) {
          const restored = Object.assign({}, archivedExisting);
          delete restored.archivedAt;
          nextActive.push(restored);
          nextActiveAcNumbers.add(number);
          restoredCount += 1;
          Array.from(archiveMap.entries()).forEach(function(entry) {
            const key = entry[0];
            const value = entry[1];
            if (getKassaNumberKey(value) === number && normalizeKassaTypeCode(value && value.type) === "AC") archiveMap.delete(key);
          });
        } else {
          nextActive.push(item);
          nextActiveAcNumbers.add(number);
          addedCount += 1;
        }
      });

      kassaData = nextActive;
      kassaArchive = Array.from(archiveMap.values());
      showToast("Account: +" + addedCount + ", восстановлено " + restoredCount + ", архив " + archivedCount, 1800);
      finishKassaDatabaseLoad();
    }

    async function loadKassaFile(file) {
      if (!file) return;
      const lowerName = file.name.toLowerCase();
      let rows = [];

      if (lowerName.endsWith(".xlsx") || lowerName.endsWith(".xls")) {
        const imported = await readXlsxRows(file);
        if (imported && imported.kind === "kassaBot") {
          applyKassaBotImport(imported);
          return;
        }
        if (imported && imported.kind === "melbet") {
          applyMelbetKassaImport(imported);
          return;
        }
        rows = Array.isArray(imported) ? imported : [];
      } else if (lowerName.endsWith(".csv")) {
        rows = parseCsvRows(await file.text());
      } else {
        const parsed = String(await file.text())
          .split(/\r?\n/)
          .map(parseKassaTxtLine)
          .filter(Boolean);
        kassaData = parsed.filter(function(item) {
          return !item.archived && item.number && item.name;
        });
        applyRucashManagerRule(kassaData);
        const archivedFromFile = parsed.filter(function(item) {
          return item.archived && item.name;
        });
        if (archivedFromFile.length) {
          const archiveKeys = new Set(kassaArchive.map(getKassaKey));
          archivedFromFile.forEach(function(item) {
            if (!archiveKeys.has(getKassaKey(item))) kassaArchive.push(item);
          });
        }
        finishKassaDatabaseLoad();
        return;
      }

      kassaData = rowsToKassaData(rows);
      applyRucashManagerRule(kassaData);
      finishKassaDatabaseLoad();
    }

    async function readXlsxRows(file) {
      if (!window.XLSX) {
        showToast("XLSX библиотека не загрузилась", 1200);
        return [];
      }
      const buffer = await file.arrayBuffer();
      const workbook = XLSX.read(buffer, { type: "array", cellDates: true });
      if (isKassaBotWorkbook(workbook)) return readKassaBotWorkbook(workbook);
      if (isMelbetAccountWorkbook(workbook)) return readMelbetAccountWorkbook(workbook);
      const firstSheet = workbook.Sheets[workbook.SheetNames[0]];
      return XLSX.utils.sheet_to_json(firstSheet, { header: 1, raw: false, defval: "" });
    }

    function finishKassaDatabaseLoad() {
      applyRucashManagerRule(kassaData);
      applyRucashManagerRule(kassaArchive);
      kassaDatabaseVersion = "Версия базы " + formatKassaVersionDate();
      animateThinLoadBar(kassaLoadBar);
      updateKassaDbVersionBadge(activeView === "kassa");
      renderKassaResults(getVisibleKassaList());
      renderKassaEmptyState(kassaData.length ? "Выберите кассу" : "В базе не найдено касс");
      downloadEditedHtmlCopy();
    }

    function formatKassaVersionDate() {
      const now = new Date();
      const year = String(now.getFullYear()).slice(-2);
      const month = String(now.getMonth() + 1).padStart(2, "0");
      const day = String(now.getDate()).padStart(2, "0");
      return [year, month, day].join(".");
    }

    function searchKassa() {
      renderKassaResults(getVisibleKassaList());
    }

    function renderKassaResults(list) {
      if (kassaCreateMode) {
        renderKassaCreatePreview();
        return;
      }
      kassaResults.innerHTML = "";

      if (!list.length) {
        const empty = document.createElement("div");
        empty.className = "kc-empty";
        empty.textContent = getVisibleKassaSource().length ? "Ничего не найдено" : (kassaArchiveMode ? "Архив пуст" : "Загрузите базу данных");
        kassaResults.appendChild(empty);
        return;
      }

      list.forEach(function(item) {
        const row = document.createElement("div");
        row.className = "kc-result-item" + (kassaDeleteMode ? " delete-mode" : "") + (kassaRestoreMode ? " restore-mode" : "");
        if (kassaDeleteSelection.has(getKassaKey(item))) row.classList.add("delete-selected");
        if (kassaRestoreSelection.has(getKassaKey(item))) row.classList.add("restore-selected");

        const content = document.createElement("div");
        content.className = "kc-result-content";

        const main = document.createElement("span");
        main.className = "kc-result-main" + (kassaArchiveMode ? " kc-result-archived" : "");
        main.textContent = kassaArchiveMode ? (item.name || [item.number, item.name].filter(Boolean).join(" ")) : [item.number, item.name].filter(Boolean).join(" ");
        content.appendChild(main);

        const tag = createKassaTypeTag(item);
        if (tag) content.appendChild(tag);

        row.appendChild(content);
        row.addEventListener("click", function() {
          if (kassaRestoreMode && kassaArchiveMode) {
            toggleKassaRestoreSelection(item);
            return;
          }
          if (kassaDeleteMode && !kassaArchiveMode) {
            toggleKassaDeleteSelection(item);
            return;
          }
          showKassaDetails(item);
        });
        kassaResults.appendChild(row);
      });
    }

    function renderKassaEmptyState(text) {
      if (kassaCreateMode && kassaCreateDraft) {
        showKassaDetails(kassaCreateDraft);
        return;
      }
      currentKassaDetailsItem = null;
      kassaEditMode = false;
      kassaDetails.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "kc-empty";
      empty.textContent = text;
      kassaDetails.appendChild(empty);
      appendKassaControls();
    }

    function showKassaDetails(item) {
      currentKassaDetailsItem = item;
      kassaDetails.innerHTML = "";

      addKassaField("Номер", item.number, item, "number");
      addKassaField("Название", item.name, item, "name");
      addKassaField("Метка", kassaEditMode ? item.type : getKassaDisplayTypeCode(item) || getKassaTypeLabel(item.type), item, "type");
      addKassaField("Менеджер", item.manager, item, "manager");
      addKassaField("ФГ", item.fg, item, "fg");
      addKassaField("Гео", item.geo, item, "geo");
      addKassaContactsField("Контакты", item.contacts, item, "contacts");
      addKassaField("Дата начала", item.startDate, item, "startDate");
      addKassaField("Валюта", item.currency, item, "currency");
      if (item.account || kassaEditMode) addKassaField("Номер счета", item.account, item, "account");
      if (kassaAliasRevealItem === item || kassaAliasRevealKey === getKassaKey(item)) addKassaAliasesField("Доп. названия", item.aliases, item, "aliases");
      if (!kassaEditMode) addKassaComboField(item);
      appendKassaControls();
    }

    function addKassaField(label, text, item, key) {
      if (!kassaEditMode && !text && label !== "Номер" && label !== "Название" && label !== "Дата начала") return;
      const field = document.createElement("div");
      const duplicateFields = kassaCreateMode ? getKassaDuplicateFields(item, null) : {};
      const duplicateItem = duplicateFields[key];
      field.className = "kc-field" + (kassaEditMode ? " editing" : "") + (duplicateItem ? " kc-field-duplicate" : "");

      const labelEl = document.createElement("div");
      labelEl.className = "kc-label";
      labelEl.textContent = label;
      field.appendChild(labelEl);

      if (kassaEditMode && item && key) {
        if (key === "type") {
          const wrap = document.createElement("div");
          wrap.className = "kc-type-checks";
          const typeOptions = ["RC", "AC", "OMD", "KG"];
          let currentTypes = normalizeKassaTypeCodes(item.type || text || "AC");
          if (!currentTypes.length) currentTypes = ["AC"];
          function saveCheckedTypes() {
            const selected = Array.from(wrap.querySelectorAll("input:checked")).map(function(input) { return input.value; });
            updateKassaItemField(item, key, (selected.length ? selected : ["AC"]).join(" "));
          }
          typeOptions.forEach(function(optionValue) {
            const optionLabel = document.createElement("label");
            optionLabel.className = "kc-type-check";
            const input = document.createElement("input");
            input.type = "checkbox";
            input.value = optionValue;
            input.checked = currentTypes.indexOf(optionValue) !== -1;
            input.addEventListener("change", saveCheckedTypes);
            const textEl = document.createElement("span");
            textEl.textContent = optionValue;
            optionLabel.appendChild(input);
            optionLabel.appendChild(textEl);
            wrap.appendChild(optionLabel);
          });
          field.appendChild(wrap);
          kassaDetails.appendChild(field);
          return;
        }
        const input = document.createElement("input");
        input.className = "kc-field-input";
        input.type = "text";
        input.value = text || "";
        input.addEventListener("input", function() {
          updateKassaItemField(item, key, input.value);
          updateKassaDuplicateFieldMarker(field, key, item);
        });
        if (key === "name") {
          input.addEventListener("click", function() { handleKassaNameRevealClick(item); });
          labelEl.addEventListener("click", function(event) { event.stopPropagation(); handleKassaNameRevealClick(item); });
        }
        field.appendChild(input);
        if (duplicateItem) {
          const note = document.createElement("div");
          note.className = "kc-duplicate-note";
          note.textContent = "Совпадение: " + getKassaDuplicateName(duplicateItem);
          field.appendChild(note);
        }
        kassaDetails.appendChild(field);
        return;
      }

      const valueEl = document.createElement("div");
      valueEl.textContent = text || "";
      field.appendChild(valueEl);
      field.addEventListener("click", function() {
        if (key === "name") handleKassaNameRevealClick(item);
        copyText(text || "");
        field.classList.add("copied");
        window.setTimeout(function() {
          field.classList.remove("copied");
        }, 800);
      });

      kassaDetails.appendChild(field);
    }

    function addKassaContactsField(label, contacts, item, key) {
      const list = normalizeKassaContacts(contacts);
      if (!kassaEditMode && !list.length) return;
      const field = document.createElement("div");
      field.className = "kc-field" + (kassaEditMode ? " editing" : "");

      const labelEl = document.createElement("div");
      labelEl.className = "kc-label";
      labelEl.textContent = label;
      field.appendChild(labelEl);

      if (kassaEditMode && item && key) {
        const input = document.createElement("input");
        input.className = "kc-field-input";
        input.type = "text";
        input.value = list.join(" ");
        input.addEventListener("input", function() {
          updateKassaItemField(item, key, normalizeKassaContacts(input.value));
        });
        field.appendChild(input);
        kassaDetails.appendChild(field);
        return;
      }

      const wrap = document.createElement("div");
      wrap.className = "kc-contacts-wrap";
      if (!list.length) {
        const empty = document.createElement("span");
        empty.className = "kc-contacts-empty";
        empty.textContent = "Не указаны";
        wrap.appendChild(empty);
      } else {
        list.forEach(function(contact) {
          const chip = document.createElement("button");
          chip.className = "kc-contact-chip";
          chip.type = "button";
          chip.textContent = contact;
          chip.title = "Скопировать контакт";
          chip.addEventListener("click", function(event) {
            event.stopPropagation();
            copyText(contact);
            chip.classList.add("copied");
            window.setTimeout(function() { chip.classList.remove("copied"); }, 800);
          });
          wrap.appendChild(chip);
        });
      }
      field.appendChild(wrap);
      kassaDetails.appendChild(field);
    }

    function addKassaAliasesField(label, aliases, item, key) {
      const field = document.createElement("div");
      field.className = "kc-field editing";
      const labelEl = document.createElement("div");
      labelEl.className = "kc-label";
      labelEl.textContent = label;
      field.appendChild(labelEl);
      const textarea = document.createElement("textarea");
      textarea.className = "kc-field-textarea";
      textarea.placeholder = "Одно название на строку";
      textarea.value = getKassaAliases(item).join("\n");
      textarea.addEventListener("input", function() {
        updateKassaItemField(item, key, textarea.value);
      });
      field.appendChild(textarea);
      kassaDetails.appendChild(field);
    }

    function addKassaComboField(item) {
      const text = getKassaComboText(item);
      const field = document.createElement("div");
      field.className = "kc-field";

      const labelEl = document.createElement("div");
      labelEl.className = "kc-label";
      labelEl.textContent = "Комбо";

      const valueEl = document.createElement("div");
      valueEl.className = "kc-combo-value";

      const textEl = document.createElement("span");
      textEl.className = "kc-combo-text";
      textEl.textContent = text;
      valueEl.appendChild(textEl);

      field.appendChild(labelEl);
      field.appendChild(valueEl);
      field.addEventListener("click", function() {
        copyText(text || "");
        field.classList.add("copied");
        window.setTimeout(function() {
          field.classList.remove("copied");
        }, 800);
      });

      kassaDetails.appendChild(field);
    }

    function fuzzyKassaMatch(text, query) {
      if (!query) return true;
      const value = String(text || "").toLowerCase();
      let textIndex = 0;

      for (let queryIndex = 0; queryIndex < query.length; queryIndex += 1) {
        textIndex = value.indexOf(query[queryIndex], textIndex);
        if (textIndex === -1) return false;
        textIndex += 1;
      }

      return true;
    }

    /* Карточки храним прямо в HTML-копии. */
    function readDatabaseCards() {
      try {
        return JSON.parse(databaseCardsData.textContent || "[]");
      } catch (error) {
        return [];
      }
    }

    function writeDatabaseCards() {
      databaseCardsData.textContent = serializeDatabaseCards();
    }

    function serializeDatabaseCards() {
      return JSON.stringify(databaseCards, null, 2).replace(/<\//g, "<\\/");
    }

    function serializeKassaDatabase() {
      applyRucashManagerRule(kassaData);
      applyRucashManagerRule(kassaArchive);
      applyDefaultKassaAliases(kassaData);
      applyDefaultKassaAliases(kassaArchive);
      return JSON.stringify({
        version: kassaDatabaseVersion,
        archive: kassaArchive,
        rows: kassaData
      }, null, 2).replace(/<\//g, "<\\/");
    }

    function buildKassaDatabaseCodeBlock() {
      const versionText = kassaDatabaseVersion || "пусто";
      return [
        "// --------------НАЧАЛО БАЗЫ ------------",
        "// " + versionText,
        "    const EMBEDDED_KASSA_DATABASE = " + serializeKassaDatabase() + ";",
        "    // ------------КОНЕЦ БАЗЫ---------------"
      ].join("\n");
    }

    function renderDatabaseCards() {
      databaseCardsGrid.innerHTML = "";
      databaseCardsGrid.classList.toggle("is-empty", !databaseCards.length);

      if (!databaseCards.length) {
        const empty = document.createElement("div");
        empty.className = "database-empty";
        empty.textContent = "Карточек пока нет";
        databaseCardsGrid.appendChild(empty);
        return;
      }

      databaseCards.forEach(function(card) {
        const item = document.createElement("div");
        item.className = "database-card" + (databaseEditMode ? " edit-mode" : "") + (activeDatabaseEditCardId === card.id ? " edit-selected" : "");
        item.dataset.cardType = card.type || "";
        item.setAttribute("role", "button");
        item.setAttribute("tabindex", "0");

        const type = document.createElement("span");
        type.textContent = getDatabaseTypeLabel(card.type);

        const title = document.createElement("b");
        title.textContent = card.title || "Без названия";

        const preview = document.createElement("p");
        preview.textContent = getDatabasePreview(card);

        if (databaseEditMode) {
          const deleteBtn = document.createElement("button");
          deleteBtn.className = "database-card-delete-btn";
          deleteBtn.type = "button";
          deleteBtn.textContent = "X";
          deleteBtn.title = "Удалить карточку";
          deleteBtn.addEventListener("click", function(event) {
            event.stopPropagation();
            deleteDatabaseCard(card);
          });
          item.appendChild(deleteBtn);
        }

        item.appendChild(title);
        item.appendChild(preview);
        item.appendChild(type);
        item.addEventListener("click", function() {
          if (databaseEditMode) {
            openDatabaseEditModal(card);
            return;
          }
          openDatabaseCard(card);
        });
        item.addEventListener("keydown", function(event) {
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          if (databaseEditMode) {
            openDatabaseEditModal(card);
            return;
          }
          openDatabaseCard(card);
        });

        databaseCardsGrid.appendChild(item);
      });
    }

    function getDatabaseTypeLabel(type) {
      if (type === "link") return "🔗";
      if (type === "file") return "📎";
      return "📝";
    }

    function getDatabasePreview(card) {
      if (card.type === "link") return card.address || "";
      if (card.type === "file") return card.fileName || "📎";
      return card.content || "";
    }

    function openDatabaseCard(card) {
      if (card.type === "link" && card.address) {
        window.open(card.address, "_blank", "noopener");
        return;
      }

      if (card.type === "file" && card.dataUrl) {
        downloadBlobUrl(card.dataUrl, card.fileName || card.title || "file");
        return;
      }

      copyText(card.content || "");
    }

    function setDatabaseEditMode(enabled) {
      databaseEditMode = Boolean(enabled);
      if (!databaseEditMode) activeDatabaseEditCardId = null;
      if (editDatabaseCardBtn) {
        editDatabaseCardBtn.classList.toggle("active", databaseEditMode);
        editDatabaseCardBtn.title = databaseEditMode ? "Выйти из режима редактирования карточек" : "Редактировать карточку";
      }
      renderDatabaseCards();
    }

    function toggleDatabaseEditMode() {
      setDatabaseEditMode(!databaseEditMode);
    }

    function configureDatabaseForm(type) {
      databaseCardContent.hidden = type !== "text";
      databaseCardAddress.hidden = type !== "link";
      databaseCardFile.hidden = true;
      databaseCardFileLabel.hidden = type !== "file";
      databaseCardTitle.placeholder = type === "text" ? "Заголовок" : "Название";
      databaseCardContent.placeholder = "Содержание";
      databaseCardAddress.placeholder = "Адрес";
    }

    function openDatabaseModal() {
      activeDatabaseEditCardId = null;
      activeDatabaseType = null;
      databaseModal.hidden = false;
      databaseModalTitle.textContent = "Создать карточку";
      databaseTypeGrid.hidden = false;
      databaseCardForm.hidden = true;
      databaseCardForm.reset();
      databaseCardFileName.textContent = "";
      showToast("Выберите тип карточки", 900);
    }

    function closeDatabaseModal() {
      databaseModal.hidden = true;
      activeDatabaseEditCardId = null;
      activeDatabaseType = null;
      databaseCardForm.reset();
      databaseCardFileName.textContent = "";
      renderDatabaseCards();
    }

    function chooseDatabaseType(type) {
      activeDatabaseEditCardId = null;
      activeDatabaseType = type;
      databaseModalTitle.textContent = "Создать: " + getDatabaseTypeLabel(type).toLowerCase();
      databaseTypeGrid.hidden = true;
      databaseCardForm.hidden = false;
      configureDatabaseForm(type);
      databaseCardFileName.textContent = "";
      databaseCardTitle.focus();
    }

    function openDatabaseEditModal(card) {
      if (!card) return;
      activeDatabaseEditCardId = card.id;
      activeDatabaseType = card.type;
      databaseModal.hidden = false;
      databaseModalTitle.textContent = "Редактирование: " + getDatabaseTypeLabel(card.type).toLowerCase();
      databaseTypeGrid.hidden = true;
      databaseCardForm.hidden = false;
      databaseCardForm.reset();
      configureDatabaseForm(card.type);
      databaseCardTitle.value = card.title || "";
      databaseCardContent.value = card.content || "";
      databaseCardAddress.value = card.address || "";
      databaseCardFileName.textContent = card.type === "file" ? (card.fileName ? "Текущий файл: " + card.fileName : "📎 не выбран") : "";
      renderDatabaseCards();
      databaseCardTitle.focus();
    }

    function deleteDatabaseCard(card) {
      if (!card) return;
      const confirmed = window.confirm("Удалить карточку?\n" + (card.title || "Без названия"));
      if (!confirmed) return;
      databaseCards = databaseCards.filter(function(item) {
        return item.id !== card.id;
      });
      if (activeDatabaseEditCardId === card.id) activeDatabaseEditCardId = null;
      writeDatabaseCards();
      renderDatabaseCards();
      animateThinLoadBar(databaseLoadBar);
      markDatabaseCardsUnsynced();
      showToast("Карточка удалена", 900);
    }

    async function saveDatabaseCard(event) {
      event.preventDefault();
      if (!activeDatabaseType) return;

      const editingIndex = activeDatabaseEditCardId ? databaseCards.findIndex(function(item) {
        return item.id === activeDatabaseEditCardId;
      }) : -1;
      const previousCard = editingIndex >= 0 ? databaseCards[editingIndex] : null;
      const card = {
        id: previousCard ? previousCard.id : String(Date.now()),
        type: activeDatabaseType,
        title: databaseCardTitle.value.trim()
      };

      if (activeDatabaseType === "link") {
        card.address = databaseCardAddress.value.trim();
        if (!card.title || !card.address) return;
        if (!/^[a-z][a-z0-9+.-]*:/i.test(card.address)) {
          card.address = "https://" + card.address;
        }
      } else if (activeDatabaseType === "text") {
        card.content = databaseCardContent.value.trim();
        if (!card.title || !card.content) return;
      } else {
        const file = databaseCardFile.files[0];
        if (!card.title || (!file && !previousCard)) return;
        if (file) {
          card.fileName = file.name;
          card.mime = file.type || "application/octet-stream";
          card.dataUrl = await readFileAsDataUrl(file);
        } else {
          card.fileName = previousCard.fileName;
          card.mime = previousCard.mime;
          card.dataUrl = previousCard.dataUrl;
        }
      }

      if (previousCard) {
        databaseCards.splice(editingIndex, 1, card);
      } else {
        databaseCards.push(card);
      }
      writeDatabaseCards();
      renderDatabaseCards();
      closeDatabaseModal();
      animateThinLoadBar(databaseLoadBar);
      markDatabaseCardsUnsynced();
      showToast(previousCard ? "Карточка обновлена" : "Карточка создана", 900);
    }

    function readFileAsDataUrl(file) {
      return new Promise(function(resolve, reject) {
        const reader = new FileReader();
        reader.onload = function() {
          resolve(reader.result);
        };
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
    }

    function downloadEditedHtmlCopy() {
      writeDatabaseCards();
      const clone = document.documentElement.cloneNode(true);
      const fadeOverlay = clone.querySelector("#themeFadeOverlay");
      if (fadeOverlay && fadeOverlay.parentNode) fadeOverlay.parentNode.removeChild(fadeOverlay);
      clone.querySelectorAll(".syncing").forEach(function(node) { node.classList.remove("syncing"); });
      clone.querySelectorAll(".thin-load-bar.active").forEach(function(node) { node.classList.remove("active"); node.style.transition = ""; node.style.width = "0"; });
      const cloneSyncBadge = clone.querySelector("#kassaUnsyncBadge");
      if (cloneSyncBadge) {
        cloneSyncBadge.hidden = false;
        cloneSyncBadge.classList.remove("syncing", "unsynced");
        cloneSyncBadge.classList.add("synced");
        cloneSyncBadge.textContent = "синхронизировано";
        cloneSyncBadge.title = "Синхронизировано: " + getLastSyncDateText();
      }

      const cloneBody = clone.querySelector("body");
      if (cloneBody) {
        cloneBody.classList.toggle("settings-mode", settingsModeActive);
        cloneBody.dataset.settingsMode = settingsModeActive ? "1" : "0";
        cloneBody.dataset.settingsGearDisabled = settingsGearDisabled ? "1" : "0";
      }
      const cloneSettingsBtn = clone.querySelector("#settingsModeBtn");
      if (cloneSettingsBtn) {
        cloneSettingsBtn.classList.toggle("active", settingsModeActive);
        cloneSettingsBtn.classList.toggle("settings-disabled", settingsGearDisabled);
        cloneSettingsBtn.setAttribute("aria-pressed", settingsModeActive ? "true" : "false");
        cloneSettingsBtn.setAttribute("aria-disabled", settingsGearDisabled ? "true" : "false");
      }
      const cloneSettingsPanel = clone.querySelector("#settingsPanel");
      if (cloneSettingsPanel && settingsModeActive) cloneSettingsPanel.open = true;
      const cloneSettingsToast = clone.querySelector("#settingsModeToast");
      if (cloneSettingsToast) cloneSettingsToast.hidden = !settingsModeActive;

      clone.querySelectorAll(".side-nav .btn[data-view]").forEach(function(button) {
        if (button.dataset.settingsHidden !== "1") button.dataset.settingsHidden = "0";
        const container = button.id === "navKassaCheckerBtn" ? (button.closest(".kassa-nav-wrap") || button) : button;
        container.classList.toggle("settings-tab-hidden", button.dataset.settingsHidden === "1");
      });

      const modal = clone.querySelector("#databaseModal");
      if (modal) modal.hidden = true;
      const dataNode = clone.querySelector("#databaseCardsData");
      if (dataNode) dataNode.textContent = serializeDatabaseCards();
      const cloneViews = {
        converter: clone.querySelector("#converterView"),
        templates: clone.querySelector("#templatesView"),
        kassa: clone.querySelector("#kassaCheckerView"),
        knowledge: clone.querySelector("#knowledgeBaseView"),
        afterburner: clone.querySelector("#afterburnerView")
      };
      const cloneNavSelectorByView = {
        converter: "#navConverterBtn",
        templates: "#navTemplatesBtn",
        kassa: "#navKassaCheckerBtn",
        knowledge: "#navKnowledgeBtn",
        afterburner: "#navAfterburnerBtn"
      };
      const cloneDefaultView = settingsModeActive
        ? "knowledge"
        : (["knowledge", "converter", "templates", "kassa", "afterburner"].find(function(view) {
            const button = clone.querySelector(cloneNavSelectorByView[view]);
            return button && button.dataset.settingsHidden !== "1";
          }) || "knowledge");
      Object.keys(cloneViews).forEach(function(key) {
        if (cloneViews[key]) cloneViews[key].classList.toggle("hidden", key !== cloneDefaultView);
      });
      const cloneTitle = clone.querySelector("#sectionTitle");
      if (cloneTitle) cloneTitle.textContent = getViewTitle(cloneDefaultView);
      ["#converterModeSwitch", "#templateModeSwitch", "#kassaModeSwitch", "#commandListBtn", "#kassaDbVersionBadge"].forEach(function(selector) {
        const node = clone.querySelector(selector);
        if (node) node.hidden = true;
      });
      const cloneNavs = clone.querySelectorAll(".side-nav .btn");
      cloneNavs.forEach(function(btn) { btn.classList.remove("active", "primary"); });
      const cloneActiveBtn = clone.querySelector(cloneNavSelectorByView[cloneDefaultView]);
      if (cloneActiveBtn) cloneActiveBtn.classList.add("active", "primary");
      const cloneNotesHost = clone.querySelector("#notesConsoleHost");
      if (cloneNotesHost && cloneNotesHost.parentNode) cloneNotesHost.parentNode.removeChild(cloneNotesHost);
      const cloneNotes = clone.querySelector("#notesArea");
      if (cloneNotes) {
        cloneNotes.hidden = false;
        cloneNotes.setAttribute("data-command-mode", "0");
      }
      const cloneNotesSummary = clone.querySelector("#notesSection summary");
      if (cloneNotesSummary) cloneNotesSummary.textContent = "Блокнот";
      const cloneCommandListBody = clone.querySelector("#commandListBody");
      if (cloneCommandListBody) cloneCommandListBody.textContent = "";
      let html = "<!doctype html>\n" + clone.outerHTML;
      html = html.replace(/\/\/ --------------НАЧАЛО БАЗЫ ------------[\s\S]*?\/\/ ------------КОНЕЦ БАЗЫ---------------/, buildKassaDatabaseCodeBlock());
      html = html.replace(/\/\/ --------------НАЧАЛО СТАНДАРТНЫХ ШАБЛОНОВ ------------[\s\S]*?\/\/ ------------КОНЕЦ СТАНДАРТНЫХ ШАБЛОНОВ---------------/, buildStandardTemplateSourcesCodeBlock());
      const blob = new Blob([html], { type: "text/html;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      downloadBlobUrl(url, getEditedHtmlFileName());
      window.setTimeout(function() {
        URL.revokeObjectURL(url);
      }, 1000);
    }

    function downloadBlobUrl(url, fileName) {
      const link = document.createElement("a");
      link.href = url;
      link.download = fileName;
      document.body.appendChild(link);
      link.click();
      link.remove();
    }

    function getSyncVersionSuffix() {
      const now = new Date();
      const hours = now.getHours();
      const minutes = now.getMinutes();
      const index = hours >= 7 && hours < 15 ? "a" : (hours >= 15 && hours < 18 ? "b" : "c");
      const code = Math.abs((minutes * hours) - minutes) % 100;
      return "[" + index + String(code).padStart(2, "0") + "]";
    }

    function getEditedHtmlFileName() {
      const rawName = decodeURIComponent((window.location.pathname.split("/").pop() || "Web L0 3.1.html"));
      const cleanName = rawName.replace(/\s*\[(?:eddited|[abc]\d{2})\](?=\.html?$)/i, "");
      return cleanName.replace(/\.html?$/i, " " + getSyncVersionSuffix() + ".html");
    }

    function emptyParsedTicket() {
      return {
        id: null,
        dateTime: null,
        amount: null,
        caseType: null,
        agent: null,
        code: null,
        transaction: null,
        referral: null,
        geo: "РФ"
      };
    }

    copyInputAction.addEventListener("click", function() {
      copyText(inputText.value || "");
    });
    copyInputAction.addEventListener("keydown", function(event) {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      copyText(inputText.value || "");
    });
    if (copyReserveInputAction && reserveInputText) {
      copyReserveInputAction.addEventListener("click", function() {
        copyText(reserveInputText.value || "");
      });
      copyReserveInputAction.addEventListener("keydown", function(event) {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        copyText(reserveInputText.value || "");
      });
    }
    if (reserveTitleOutput) reserveTitleOutput.addEventListener("click", function() {
      copyText(reserveTitleOutput.textContent || "");
    });
    if (reserveOutput) reserveOutput.addEventListener("click", function() {
      copyText(reserveOutput.textContent || "");
    });
    if (reserveLineOutput) reserveLineOutput.addEventListener("click", function() {
      copyText(reserveLineOutput.textContent || "");
    });
    if (reserveInputText) {
      reserveInputText.addEventListener("input", function() {
        localStorage.setItem(RESERVE_DRAFT_KEY, reserveInputText.value);
        transformReserveDebounced();
      });
      reserveInputText.addEventListener("paste", function() {
        window.setTimeout(transformReserve, 0);
      });
      reserveInputText.addEventListener("keydown", function(event) {
        if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
          transformReserve();
        }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "v") {
          window.setTimeout(transformReserve, 0);
        }
      });
    }
    ticketTitleOutput.addEventListener("click", copyTicketTitle);
    ticketOutput.addEventListener("click", copyTicket);
    ticketLineOutput.addEventListener("click", copyTicketLine);
    youTrackParserBtn.addEventListener("click", openYouTrackParser);
    if (reserveYouTrackParserBtn) reserveYouTrackParserBtn.addEventListener("click", openReserveYouTrackParser);
    if (executorSelect) executorSelect.addEventListener("change", saveExecutorChoice);
    if (directionSelect) directionSelect.addEventListener("change", function() {
      ticketTitleOutput.textContent = TicketFormatter.formatTicketTitle(currentParsed, directionSelect.value);
      showToast("Направление: " + directionSelect.value, 700);
    });
    if (reserveExecutorSelect) reserveExecutorSelect.addEventListener("change", function() { localStorage.setItem(EXECUTOR_KEY + "Reserve", reserveExecutorSelect.value); });
    if (reserveDirectionSelect) reserveDirectionSelect.addEventListener("change", updateReserveDirection);
    if (reserveOutputModeSwitch) {
      reserveOutputModeSwitch.addEventListener("click", chooseReserveOutputModeByClick);
      reserveOutputModeSwitch.addEventListener("keydown", function(event) {
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
          event.preventDefault();
          const index = RESERVE_OUTPUT_MODES.indexOf(reserveOutputMode);
          const delta = event.key === "ArrowRight" ? 1 : -1;
          const next = (index + delta + RESERVE_OUTPUT_MODES.length) % RESERVE_OUTPUT_MODES.length;
          setReserveOutputMode(RESERVE_OUTPUT_MODES[next] || "sb");
          return;
        }
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        toggleReserveOutputMode();
      });
    }
    if (openConsoleBtn) {
      openConsoleBtn.addEventListener("click", function() {
        if (consoleVisible) {
          restoreCommentsPanel();
          return;
        }
        animateConsoleLoadBar(showAfterburnerConsole);
      });
    }
    function registerNavClick(view) {
      if (!navClickCounters.hasOwnProperty(view)) return;
      navClickCounters[view] += 1;
      window.setTimeout(function() {
        navClickCounters[view] = 0;
      }, 900);
      if (navClickCounters[view] >= 4) {
        navClickCounters[view] = 0;
        window.open(navQuadClickLinks[view], "_blank", "noopener");
      }
    }

    function registerVersionClick() {
      versionClickCount += 1;
      window.clearTimeout(versionClickTimer);
      versionClickTimer = window.setTimeout(function() {
        versionClickCount = 0;
      }, 1500);
      if (versionClickCount >= 4) {
        versionClickCount = 0;
        window.clearTimeout(versionClickTimer);
        applyTheme("pink", true);
      }
    }

    const sidebarVersion = document.getElementById("sidebarVersion");
    sidebarVersion.addEventListener("click", function(event) {
      event.stopPropagation();
      showToast(sidebarVersion.getAttribute("title") || "2026.06.10", 900);
      registerVersionClick();
    });
    sidebarVersion.addEventListener("dblclick", function(event) {
      event.stopPropagation();
      toggleNotesCommandMode();
    });

    if (retentionInputText) {
      retentionInputText.value = localStorage.getItem(RETENTION_DRAFT_KEY) || "";
      retentionInputText.addEventListener("input", function() { renderRetentionFromState(true); });
    }
    if (retentionKindSwitch) retentionKindSwitch.addEventListener("click", function() {
      if (currentRetentionParsed.legacy) { showToast("Переключение доступно только для заявок депозитов и файлчеков", 1100); return; }
      retentionKind = retentionKind === "freebet" ? "freespin" : "freebet";
      retentionKindSwitch.dataset.mode = retentionKind;
      retentionKindSwitch.setAttribute("aria-checked", retentionKind === "freespin" ? "true" : "false");
      renderRetentionFromState(false);
    });
    if (retentionYouTrackParserBtn) retentionYouTrackParserBtn.addEventListener("click", openRetentionYouTrackParser);
    if (copyRetentionInputAction) copyRetentionInputAction.addEventListener("click", function() { copyText(retentionInputText ? retentionInputText.value : ""); });
    if (retentionTitleOutput) retentionTitleOutput.addEventListener("click", function() { copyText(retentionTitleOutput.textContent || ""); });
    if (retentionOutput) retentionOutput.addEventListener("click", function() { copyText(retentionOutput.dataset.copyText || retentionOutput.textContent || ""); });
    if (retentionLineOutput) retentionLineOutput.addEventListener("click", function() { copyText(retentionLineOutput.textContent || ""); });
    renderRetentionFromState(true);

    if (converterModeSwitch) {
      converterModeSwitch.addEventListener("click", toggleConverterMode);
      converterModeSwitch.addEventListener("keydown", function(event) {
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          setConverterMode("tickets", true);
          return;
        }
        if (event.key === "ArrowRight") {
          event.preventDefault();
          setConverterMode("reserves", true);
          return;
        }
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        toggleConverterMode();
      });
    }
    if (templateModeSwitch) {
      templateModeSwitch.addEventListener("click", toggleTemplateMode);
      templateModeSwitch.addEventListener("keydown", function(event) {
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          setTemplateMode("standard", true);
          return;
        }
        if (event.key === "ArrowRight") {
          event.preventDefault();
          setTemplateMode("loading", true);
          return;
        }
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        toggleTemplateMode();
      });
    }
    if (templateDownloadBtn) {
      templateDownloadBtn.addEventListener("click", function(event) {
        event.stopPropagation();
        downloadCurrentTemplateFolders();
      });
    }

    function initTemplateFolderBarScroll() {
      if (!templateFolderBar) return;
      let isDragging = false;
      let startX = 0;
      let startScrollLeft = 0;
      let moved = false;

      templateFolderBar.addEventListener("wheel", function(event) {
        if (templateFolderBar.hidden) return;
        if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
          templateFolderBar.scrollLeft += event.deltaY;
          event.preventDefault();
        }
      }, { passive: false });

      templateFolderBar.addEventListener("mousedown", function(event) {
        isDragging = true;
        moved = false;
        startX = event.pageX;
        startScrollLeft = templateFolderBar.scrollLeft;
        templateFolderBar.classList.add("dragging");
      });

      document.addEventListener("mousemove", function(event) {
        if (!isDragging) return;
        const delta = event.pageX - startX;
        if (Math.abs(delta) > 4) {
          moved = true;
          templateFolderDragSuppressClick = true;
          templateFolderBar.scrollLeft = startScrollLeft - delta;
        }
      });

      document.addEventListener("mouseup", function() {
        if (!isDragging) return;
        isDragging = false;
        templateFolderBar.classList.remove("dragging");
        if (!moved) templateFolderDragSuppressClick = false;
        window.setTimeout(function() {
          templateFolderDragSuppressClick = false;
        }, 0);
      });
    }

    initTemplateFolderBarScroll();

    sectionTitle.addEventListener("click", function() {
      if (activeView !== "templates") return;
      currentTemplateFolder = null;
      renderTemplateFolderBar();
      renderTemplateBoard();
    });
    sectionTitle.addEventListener("keydown", function(event) {
      if (activeView !== "templates" || (event.key !== "Enter" && event.key !== " ")) return;
      event.preventDefault();
      currentTemplateFolder = null;
      renderTemplateFolderBar();
      renderTemplateBoard();
    });

    navConverterBtn.addEventListener("click", function() {
      if (settingsModeActive) {
        toggleSettingsTab(navConverterBtn);
        return;
      }
      registerNavClick("converter");
      switchView("converter");
    });
    navTemplatesBtn.addEventListener("click", function() {
      if (settingsModeActive) {
        toggleSettingsTab(navTemplatesBtn);
        return;
      }
      registerNavClick("templates");
      switchView("templates");
    });
    navKassaCheckerBtn.addEventListener("click", function() {
      if (settingsModeActive) {
        toggleSettingsTab(navKassaCheckerBtn);
        return;
      }
      switchView("kassa");
    });
    navKnowledgeBtn.addEventListener("click", function() {
      if (settingsModeActive) {
        toggleSettingsTab(navKnowledgeBtn);
        return;
      }
      registerNavClick("knowledge");
      switchView("knowledge");
    });
    navAfterburnerBtn.addEventListener("click", function() {
      if (settingsModeActive) {
        toggleSettingsTab(navAfterburnerBtn);
        return;
      }
      registerNavClick("afterburner");
      switchView("afterburner");
    });
    chooseDirBtn.addEventListener("click", function(event) {
      if (standardTemplatesEnabled) {
        if (event) event.stopPropagation();
        toggleTemplateEditMenu();
        return;
      }
      templateInstallStandardMode = false;
      closeTemplateEditMenu();
      dirInput.click();
    });
    if (templateEditWrap) {
      templateEditWrap.addEventListener("click", function(event) { event.stopPropagation(); });
    }
    document.addEventListener("click", closeTemplateEditMenu);
    if (restoreStandardTemplatesBtn) {
      restoreStandardTemplatesBtn.addEventListener("click", function() {
        closeTemplateEditMenu();
        if (Array.isArray(STANDARD_TEMPLATE_SOURCES) && STANDARD_TEMPLATE_SOURCES.length) deleteStandardTemplates();
        else restoreDefaultStandardTemplates();
      });
    }
    if (setStandardTemplatesBtn) {
      setStandardTemplatesBtn.addEventListener("click", function() {
        closeTemplateEditMenu();
        templateInstallStandardMode = true;
        dirInput.click();
      });
    }
    dirInput.addEventListener("change", function(event) {
      const selectedFiles = [...event.target.files];
      if (!selectedFiles.length) {
        templateInstallStandardMode = false;
        return;
      }
      loadTemplateFiles(selectedFiles);
      event.target.value = "";
    });
    templateSearch.addEventListener("input", renderTemplateBoard);
    document.addEventListener("keydown", function(event) {
      const target = event.target;
      const isTypingField = target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
      if (activeView !== "templates" || isTypingField || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key.length !== 1 && event.key !== "Backspace") return;
      event.preventDefault();
      passiveTemplateSearch = true;
      if (event.key === "Backspace") {
        templateSearch.value = templateSearch.value.slice(0, -1);
      } else {
        templateSearch.value += event.key;
      }
      renderTemplateBoard();
    });
    if (kassaAddBtn) {
      kassaAddBtn.addEventListener("click", startKassaCreateMode);
    }
    kassaLoadBtn.addEventListener("click", function() {
      kassaFileInput.click();
    });
    kassaFileInput.addEventListener("change", function(event) {
      const file = event.target.files[0];
      if (!file) return;
      loadKassaFile(file);
      event.target.value = "";
    });
    kassaSearch.addEventListener("input", searchKassa);
    if (kassaModeSwitch) {
      kassaModeSwitch.addEventListener("click", function(event) {
        const label = event.target.closest("[data-mode]");
        if (label && label.dataset.mode) {
          setKassaFilterMode(label.dataset.mode);
          return;
        }
        cycleKassaFilterMode();
      });
    }
    if (settingsModeBtn) {
      settingsModeBtn.addEventListener("click", function() {
        if (settingsGearDisabled) return;
        toggleSettingsMode("gear");
      });
    }
    if (kassaUnsyncBadge) {
      kassaUnsyncBadge.addEventListener("click", handleKassaUnsyncActivation);
      kassaUnsyncBadge.addEventListener("keydown", handleKassaUnsyncActivation);
    }
    kassaHelpBtn.addEventListener("click", function() {
      kassaHelpModal.hidden = false;
    });
    closeKassaHelpBtn.addEventListener("click", function() {
      kassaHelpModal.hidden = true;
    });
    kassaHelpModal.addEventListener("click", function(event) {
      if (event.target === kassaHelpModal) kassaHelpModal.hidden = true;
    });
    if (kassaMelbetMoreBtn && kassaMelbetHelpModal) {
      kassaMelbetMoreBtn.addEventListener("click", function() {
        kassaMelbetHelpModal.hidden = false;
      });
    }
    if (closeKassaMelbetHelpBtn && kassaMelbetHelpModal) {
      closeKassaMelbetHelpBtn.addEventListener("click", function() {
        kassaMelbetHelpModal.hidden = true;
      });
      kassaMelbetHelpModal.addEventListener("click", function(event) {
        if (event.target === kassaMelbetHelpModal) kassaMelbetHelpModal.hidden = true;
      });
    }
    createDatabaseCardBtn.addEventListener("click", openDatabaseModal);
    if (editDatabaseCardBtn) editDatabaseCardBtn.addEventListener("click", toggleDatabaseEditMode);
    closeDatabaseModalBtn.addEventListener("click", closeDatabaseModal);
    databaseModal.addEventListener("click", function(event) {
      if (event.target === databaseModal) closeDatabaseModal();
    });
    databaseTypeGrid.addEventListener("click", function(event) {
      const button = event.target.closest("[data-card-type]");
      if (!button) return;
      chooseDatabaseType(button.dataset.cardType);
    });
    databaseCardFile.addEventListener("change", function() {
      const file = databaseCardFile.files[0];
      databaseCardFileName.textContent = file ? file.name : "";
    });
    databaseCardForm.addEventListener("submit", saveDatabaseCard);
    toggleTemplateExpandBtn.addEventListener("click", function() {
      templateExpandAll = !templateExpandAll;
      setIndicator(toggleTemplateExpandBtn, templateExpandAll);
      toggleTemplateExpandBtn.childNodes[0].nodeValue = templateExpandAll ? "Свернуть шаблоны " : "Развернуть шаблоны ";
      renderTemplateBoard();
    });
    toggleTemplateTagsBtn.addEventListener("click", function() {
      templateShowTags = !templateShowTags;
      setIndicator(toggleTemplateTagsBtn, templateShowTags);
      renderTemplateBoard();
    });
    toggleTemplateSearchModeBtn.addEventListener("click", function() {
      templateSearchMode = templateSearchMode === "Обычный" ? "Расширенный" : "Обычный";
      templateSearchModeLabel.textContent = templateSearchMode;
      renderTemplateBoard();
    });
    if (toggleDefaultTemplatesBtn) {
      toggleDefaultTemplatesBtn.addEventListener("click", function() {
        standardTemplatesEnabled = !standardTemplatesEnabled;
        updateStandardTemplatesButton();
        if (!standardTemplatesEnabled && standardTemplatesActive) {
          standardTemplatesActive = false;
          templateFiles = [];
          currentTemplateIndex = 0;
          templateMenu.innerHTML = "";
          templateBoard.innerHTML = "";
          fallbackMsg.style.display = "none";
          currentTemplateFolder = null;
          renderTemplateFolderBar();
        }
      });
    }
    inputText.addEventListener("input", transformDebounced);
    inputText.addEventListener("paste", function() {
      window.setTimeout(transform, 0);
    });
    inputText.addEventListener("keydown", function(event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        transform();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "v") {
        window.setTimeout(transform, 0);
      }
    });

    loadConverterMode();
    initializeSettingsMode();
    applyViewSwitch(activeView);
    updateConverterModeVisibility(activeView);
    renderTemplateFolderBar();
    renderFields(currentParsed);
    updateKassaModeSwitch();
    updateKassaDbVersionBadge(activeView === "kassa");
    renderKassaResults(getVisibleKassaList());
    renderKassaEmptyState(kassaData.length ? "Выберите кассу" : "Загрузите базу данных");
    renderDatabaseCards();
    loadTicketDraft();
    if (reserveInputText) {
      const savedReserve = localStorage.getItem(RESERVE_DRAFT_KEY);
      if (savedReserve) {
        reserveInputText.value = savedReserve;
        transformReserve();
      } else {
        renderReserveFromState();
      }
    }
  


/* Здесь логика Afterburner. */


  function getRequestType() {
    return isDeposit ? "Депозит" : "Вывод";
  }
    function changeProgressBarColor(color) {
      document.getElementById("progressBar").style.backgroundColor = color;
    }
let isDragging = false;

const progressBarContainer = document.getElementById("progressBarContainer");
const progressBar = document.getElementById("progressBar");

progressBarContainer.addEventListener('mousedown', startDrag);
progressBarContainer.addEventListener('touchstart', startDrag, { passive: true });
function startDrag(event) {
  isDragging = true;
  document.addEventListener('mousemove', dragProgressBar);
  document.addEventListener('touchmove', dragProgressBar, { passive: true });
  document.addEventListener('mouseup', stopDrag);
  document.addEventListener('touchend', stopDrag, { passive: true });
  event.preventDefault();
}
    function dragProgressBar(event) {
      if (isDragging) {
        const rect = progressBarContainer.getBoundingClientRect();
        const offsetX = (event.clientX || event.touches[0].clientX) - rect.left;
        const width = Math.max(0, Math.min(offsetX, rect.width));
        const progress = (width / rect.width) * 100;
        progressBar.style.width = `${progress}%`;
        document.getElementById("progressValue").value = `${Math.round(progress)}`;
      }
    }
    function stopDrag() {
      isDragging = false;
      document.removeEventListener('mousemove', dragProgressBar);
      document.removeEventListener('touchmove', dragProgressBar, { passive: true });
      document.removeEventListener('mouseup', stopDrag);
      document.removeEventListener('touchend', stopDrag, { passive: true });
    }
function updateProgressFromInput() {
  let progressValue = document.getElementById("progressValue").value;
  if (progressValue.includes('%')) {
    progressValue = progressValue.replace('%', '');
  }
  if (progressValue === '') {
    document.getElementById("progressValue").value = '';
    return;
  }

  const progress = parseInt(progressValue, 10);
  if (!isNaN(progress) && progress >= 0 && progress <= 100) {
    document.getElementById("progress").value = progress;
  } else {
    document.getElementById("progressValue").value = `${document.getElementById("progress").value}`;
  }
}
    let isDeposit = true;
    function toggleDepositWithdraw() {
      isDeposit = !isDeposit;
      document.getElementById("depositFields").style.display = isDeposit ? "block" : "none";
      document.getElementById("withdrawFields").style.display = isDeposit ? "none" : "block";
      const toggleButton = document.getElementById("toggleDepositWithdraw");
      toggleButton.textContent = isDeposit ? "Депозит" : "Вывод";
    }
    function initAfterburnerMode() {
  const toggleButton = document.getElementById("toggleDepositWithdraw");
  if (toggleButton) toggleButton.textContent = isDeposit ? "Депозит" : "Вывод";
}
initAfterburnerMode();
    function updateProgressValue() {
      const progress = document.getElementById("progress").value;
      document.getElementById("progressValue").value = `${progress}`;
    }
    function updateProgressBarColor() {
      const color = document.getElementById("progressColor").value;
      document.getElementById("progressBar").style.backgroundColor = color;
    }

async function generateRandomData() {
  const randomPlayerId = Math.floor(Math.random() * 10000);
  const randomAmount = (Math.random() * 1000).toFixed(2);
  const randomCashbox = 'Main';
  const randomDatetime = new Date().toLocaleString();
  const randomProgress = Math.floor(Math.random() * 101);
  const priorities = ["Низкий", "Средний", "Высокий", "Критический", "Максимальный"];
  const randomPriority = priorities[Math.floor(Math.random() * priorities.length)];
  const statuses = ["Новый", "В работе", "Отказано", "Одобрено", "Решено", "В апелляции"];
  const randomStatus = statuses[Math.floor(Math.random() * statuses.length)];
  if (isDeposit) {
    document.getElementById("playerId").value = randomPlayerId;
    document.getElementById("amount").value = randomAmount;
    document.getElementById("cashbox").value = randomCashbox;
    document.getElementById("datetime").value = randomDatetime;
  } else {
    document.getElementById("playerIdWithdraw").value = randomPlayerId;
    document.getElementById("withdrawCode").value = 'Withdraw' + Math.floor(Math.random() * 1000);
    document.getElementById("amountWithdraw").value = randomAmount;
    document.getElementById("cashboxWithdraw").value = randomCashbox;
    document.getElementById("datetimeWithdraw").value = randomDatetime;
  }



  document.getElementById("priority").value = randomPriority;
  document.getElementById("status").value = randomStatus;
  document.getElementById("progress").value = randomProgress;
  document.getElementById("progressValue").textContent = `${randomProgress}%`;

}
async function generateTicketId() {
  const statusRow = document.getElementById("statusRow").value
  const url = 'https://s.ru/' + statusRow;

  try {
    const response = await fetch(`https://clck.ru/--?url=${encodeURIComponent(url)}`, {
      method: 'GET',
    });

    const shortenedLink = await response.text();
    const shortenedKey = shortenedLink.replace('https://clck.ru/', '');
    console.log('Сокращенная ссылка: ' + shortenedKey);
    return shortenedKey;
  } catch (error) {
    console.error('Ошибка при сокращении ссылки:', error);
    alert('Ошибка при сокращении ссылки');
    return null;
  }
}



function generateFromText() {
  const rawText = document.getElementById("ticketTextInput").value;
  if (!rawText.trim()) {
    alert("Вставьте текст тикета");
    return;
  }
  let lines = rawText
    .split('\n')
    .map(l => l.trim())
    .filter(l => l !== '');
  if (lines[0].startsWith("http")) {
    lines.shift();
  }

  if (lines.length < 5) {
    alert("Недостаточно данных в тексте тикета");
    return;
  }

  const [
    playerId,
    datetime,
    amount,
    ticketType,
    cashbox
  ] = lines;
  isDeposit = ticketType.toLowerCase().includes("деп");

  document.getElementById("depositFields").style.display = isDeposit ? "block" : "none";
  document.getElementById("withdrawFields").style.display = isDeposit ? "none" : "block";
  document.getElementById("toggleDepositWithdraw").textContent = isDeposit ? "Депозит" : "Вывод";
  if (isDeposit) {
    document.getElementById("playerId").value = playerId;
    document.getElementById("amount").value = amount;
    document.getElementById("cashbox").value = cashbox;
    document.getElementById("datetime").value = datetime;
  } else {
    document.getElementById("playerIdWithdraw").value = playerId;
    document.getElementById("amountWithdraw").value = amount;
    document.getElementById("cashboxWithdraw").value = cashbox;
    document.getElementById("datetimeWithdraw").value = datetime;
  }
  generateRequest();
}
async function generateRequest() {
  animateThinLoadBar(afterburnerLoadBar);
  const playerId = isDeposit ? document.getElementById("playerId").value : document.getElementById("playerIdWithdraw").value;
  const requestType = getRequestType();
  const amount = isDeposit ? document.getElementById("amount").value : document.getElementById("amountWithdraw").value;
  const cashbox = isDeposit ? document.getElementById("cashbox").value : document.getElementById("cashboxWithdraw").value;
  const datetime = isDeposit ? document.getElementById("datetime").value : document.getElementById("datetimeWithdraw").value;
  const withdrawCode = isDeposit ? null : document.getElementById("withdrawCode").value;
  const priority = document.getElementById("priority").value;
  const status = document.getElementById("status").value;
  const progress = document.getElementById("progress").value;
  const progressColor = document.getElementById("progressColor").value;
  const comments = getCommentsValue();
  const encryptedData = encryptTicketData(
  requestType,
  playerId, amount, cashbox, datetime,
  withdrawCode, priority, status, progress, progressColor, comments
);
  document.getElementById("statusRow").value = encryptedData;
  const randomTicketId = await generateTicketId();
  document.getElementById("ticketId").value = randomTicketId;
  document.getElementById("displayRequestType").textContent = requestType;
  document.getElementById("displayPlayerId").textContent = playerId;
  document.getElementById("displayAmount").textContent = amount;
  document.getElementById("displayCashbox").textContent = cashbox;
  document.getElementById("displayDatetime").textContent = datetime;
  document.getElementById("displayPriority").textContent = priority;
  document.getElementById("displayStatus").textContent = status;
  document.getElementById("displayTicketId").textContent = randomTicketId;
  if (!withdrawCode) {
    document.getElementById("withdrawCodeField").style.display = "none";
  } else {
    document.getElementById("displayWithdrawCode").textContent = withdrawCode;
    document.getElementById("withdrawCodeField").style.display = "span";
  }
  updatePriorityColor(priority);
  document.getElementById("progressValue").textContent = `${progress}%`;
  document.getElementById("progressBar").style.width = `${progress}%`;
  document.getElementById("progressBar").style.backgroundColor = progressColor;
}
    function sendMoney() {
      document.getElementById("displayStatus").textContent = "Решено";
      document.getElementById("progress").value = 100;
      document.getElementById("progressBar").style.width = "100%";
    }

    function blockPlayer() {
      document.getElementById("displayStatus").textContent = "Отказано";
      document.getElementById("progress").value = 100;
      document.getElementById("progressBar").style.width = "100%";
    }

    function closeRequest() {
      document.getElementById("displayStatus").textContent = "Отказано";
      document.getElementById("progress").value = 100;
      document.getElementById("progressBar").style.width = "100%";
    }
function checkTicket() {
  const ticketId = document.getElementById("ticketStatusRow").value;
  if (ticketId) {
    const decryptedData = decryptTicketData(ticketId);

    document.getElementById("displayPlayerId").textContent = decryptedData.playerId;
    document.getElementById("displayAmount").textContent = decryptedData.amount;
    document.getElementById("displayCashbox").textContent = decryptedData.cashbox;
    document.getElementById("displayDatetime").textContent = decryptedData.datetime;

    if (decryptedData.withdrawCode) {
      document.getElementById("displayWithdrawCode").textContent = decryptedData.withdrawCode;
      document.getElementById("withdrawCodeField").style.display = "span";
    } else {
      document.getElementById("displayWithdrawCode").textContent = "-";
      document.getElementById("withdrawCodeField").style.display = "none";
    }

    document.getElementById("displayPriority").textContent = decryptedData.priority;
    document.getElementById("displayStatus").textContent = decryptedData.status;
    document.getElementById("progress").value = decryptedData.progress;
    document.getElementById("progressValue").value = `${decryptedData.progress}%`;
    document.getElementById("progressBar").style.width = `${decryptedData.progress}%`;
    const dataWithoutPrefix = ticketId.replace('https://s.ru/', '');
    document.getElementById("statusRow").value = dataWithoutPrefix
    document.getElementById("playerId").value = decryptedData.playerId;
    document.getElementById("amount").value = decryptedData.amount;
    document.getElementById("cashbox").value = decryptedData.cashbox;
    document.getElementById("datetime").value = decryptedData.datetime;
    document.getElementById("withdrawCode").value = decryptedData.withdrawCode || "";
document.getElementById("displayPriority").textContent = decryptedData.priority;
document.getElementById("displayStatus").textContent = decryptedData.status;
const prioritySelect = document.getElementById("priority");
prioritySelect.value = decryptedData.priority;
const statusSelect = document.getElementById("status");
statusSelect.value = decryptedData.status;
    document.getElementById("progress").value = decryptedData.progress;
    document.getElementById("progressValue").textContent = `${decryptedData.progress}%`;
    document.getElementById("progressBar").style.width = `${decryptedData.progress}%`;

  } else {
    alert("Пожалуйста, введите ID Тикета для проверки.");
  }
}

function checkKeyTicket() {
  const ticketKey = document.getElementById("ticketKeyStatusRow").value;
  if (ticketKey) {
      document.getElementById("ticketId").value = ticketKey
      document.getElementById("displayTicketId").textContent = ticketKey
      const redirectUrl = `https://clck.ru/${ticketKey}`;
      window.open(redirectUrl, '_blank');
      console.log(`https://clck.ru/${ticketKey}`)
  }
    
}
const prioritiesMap = {
  "Низкий": 1,
  "Средний": 2,
  "Высокий": 3,
  "Критический": 4,
  "Максимальный": 5
};

const statusesMap = {
  "Новый": 1,
  "В работе": 2,
  "Одобрено": 3,
  "Решено": 4,
  "Финализация": 5,
  "Отказано": 6,
  "В апелляции": 7,
  "Ожидание ответа от клиента": 8,
  "Ожидание ответа от платёжной системы": 9,
  "Ожидание ответа от контрагента": 10,
  "Ожидание ответа от администратора": 11,
  "Ожидание ответа от службы безопасности Melbet": 12,
  "Ожидание ответа": 13
};








function base64EncodeUnicode(str) {
  return btoa(
    encodeURIComponent(str).replace(/%([0-9A-F]{2})/g, (_, p1) =>
      String.fromCharCode('0x' + p1)
    )
  );
}

function base64DecodeUnicode(str) {
  return decodeURIComponent(
    Array.prototype.map
      .call(atob(str), c =>
        '%' + c.charCodeAt(0).toString(16).padStart(2, '0')
      )
      .join('')
  );
}
function encryptTicketData(
  requestType,
  playerId, amount, cashbox, datetime,
  withdrawCode = null,
  priority = '', status = '',
  progress = 0,
  progressColor = '#00b300',
  comments = ''
) {
  const priorityNumber = prioritiesMap[priority] || 1;
  const statusNumber = statusesMap[status] || 1;

  let data = `${requestType}|${playerId}|${amount}|${cashbox}|${datetime}|${priorityNumber}|${statusNumber}|${progress}|${progressColor}|${comments}`;
  if (withdrawCode) {
    data += `|${withdrawCode}`;
  }
  return base64EncodeUnicode(data);
}
function decryptTicketData(encryptedData) {
  const dataWithoutPrefix = encryptedData.replace('https://s.ru/', '');
  const decodedData = base64DecodeUnicode(dataWithoutPrefix);
  const parts = decodedData.split("|");

  const [
  requestType,
  playerId,
  amount,
  cashbox,
  datetime,
  priorityNumber,
  statusNumber,
  progress,
  progressColor,
  comments,
  withdrawCode
] = parts;
  const priority = Object.keys(prioritiesMap).find(key => prioritiesMap[key] == priorityNumber) || "Низкий";
  const status = Object.keys(statusesMap).find(key => statusesMap[key] == statusNumber) || "Новый";
  document.getElementById("progressBar").style.backgroundColor = progressColor;
  document.getElementById("progressColor").value = progressColor;
isDeposit = requestType === "Депозит";

document.getElementById("depositFields").style.display = isDeposit ? "block" : "none";
document.getElementById("withdrawFields").style.display = isDeposit ? "none" : "block";
document.getElementById("toggleDepositWithdraw").textContent = requestType;
document.getElementById("displayRequestType").textContent = requestType;
  updatePriorityColor(priority);
  setCommentsValue(comments);
  return {
  requestType,
  playerId,
  amount,
  cashbox,
  datetime,
  ticketId: "",
  withdrawCode,
  priority,
  status,
  progress,
  progressColor,
  comments
};

  
}
document.getElementById("statusRow").addEventListener("click", function() {
  this.select();
  document.execCommand("copy");
});
document.getElementById("ticketId").addEventListener("click", function() {
  this.select();
  document.execCommand("copy");
});
    function clearAllFields() {
      document.getElementById("playerId").value = '';
      document.getElementById("amount").value = '';
      document.getElementById("cashbox").value = '';
      document.getElementById("datetime").value = '';
      document.getElementById("withdrawCode").value = '';
      document.getElementById("ticketId").value = '';
      document.getElementById("statusRow").value = '';
      document.getElementById("priority").value = 'Низкий';
      document.getElementById("status").value = 'Новый';
      document.getElementById("progress").value = 0;
      document.getElementById("progressValue").textContent = '0%';
      document.getElementById("progressBar").style.width = '0%';
      document.getElementById("progressBar").style.backgroundColor = '#00b300';
    }
    function clearRequestCard() {
      document.getElementById("displayTicketId").textContent = '-';
      document.getElementById("displayPlayerId").textContent = '-';
      document.getElementById("displayWithdrawCode").textContent = '-';
      document.getElementById("displayAmount").textContent = '-';
      document.getElementById("displayCashbox").textContent = '-';
      document.getElementById("displayDatetime").textContent = '-';
      document.getElementById("displayPriority").textContent = '-';
      document.getElementById("displayStatus").textContent = '-';
      document.getElementById("progressBar").style.width = '0%';
      document.getElementById("progressValue").textContent = '0%';
      document.getElementById("progressBar").style.backgroundColor = '#00b300';
    }
function updatePriorityColor(priority) {
  const priorityElement = document.getElementById("displayPriority");
  priorityElement.classList.remove("low-priority", "medium-priority", "high-priority", "critical-priority", "max-priority");
  switch(priority) {
    case "Низкий":
      priorityElement.classList.add("low-priority");
      break;
    case "Средний":
      priorityElement.classList.add("medium-priority");
      break;
    case "Высокий":
      priorityElement.classList.add("high-priority");
      break;
    case "Критический":
      priorityElement.classList.add("critical-priority");
      break;
    case "Максимальный":
      priorityElement.classList.add("max-priority");
      break;
    default:
      priorityElement.classList.add("low-priority");
      break;
  }
}


    const themeSelect = document.getElementById("themeSelect");
    const themeSelectButton = document.getElementById("themeSelectButton");
    const themeSelectMenu = document.getElementById("themeSelectMenu");
    const notesArea = document.getElementById("notesArea");
    const sidebarBrand = document.getElementById("sidebarBrand");
    const topBrand = document.querySelector(".brand-name");
    const ALL_THEMES = ["theme-main", "theme-reddy", "theme-blue", "theme-red", "theme-green", "theme-yellow", "theme-black", "theme-pink", "theme-purple", "theme-white", "theme-blackred", "theme-lightgreen", "theme-cyan", "theme-teal", "theme-lightneutral", "theme-lightblue", "theme-amoled", "theme-amber", "theme-nord"];
    const LIGHT_THEME_VALUES = new Set(["reddy", "pink", "white", "lightgreen", "lightneutral", "lightblue"]);
    const NOTES_KEY = "supportNotes";
    const THEME_OPTION_COLORS = {
      main: "#ffcc00",
      blue: "#4f7cff",
      reddy: "#d71920",
      red: "#ff5a5a",
      green: "#3fbf5f",
      yellow: "#e6b84f",
      black: "#d6d6d6",
      pink: "#e96fa3",
      purple: "#a66cff",
      white: "#ffffff",
      blackred: "#ff4048",
      lightgreen: "#8df0aa",
      cyan: "#12d6df",
      teal: "#2ee6b8",
      lightneutral: "#3b82f6",
      lightblue: "#83b4ff",
      amoled: "#2f7bff",
      amber: "#ffbf3d",
      nord: "#88c0d0"
    };

    function getThemeOptionText(themeValue) {
      const option = Array.from(themeSelect.options).find(function(item) {
        return item.value === themeValue;
      });
      return option ? option.textContent : themeValue;
    }

    function getThemeOptionMarkup(themeValue, placement) {
      const color = THEME_OPTION_COLORS[themeValue] || "#fff";
      const isButton = placement === "button";
      if (themeValue === "reddy") {
        const styleColor = isButton ? "#000" : "#fff";
        return '<span class="theme-option-label" style="--theme-option-color:' + color + '">Reddy <span style="color:' + styleColor + '">Style</span></span>';
      }
      if (themeValue === "amoled") {
        return '<span class="theme-option-label"><span style="color:' + color + '">Standart</span> <span class="theme-word-dark">Dark</span></span>';
      }
      if (themeValue === "lightneutral") {
        const imperialColor = isButton ? "#000" : "#fff";
        return '<span class="theme-option-label"><span style="color:' + imperialColor + '">Imperial</span> <span style="color:' + color + '">Blue</span></span>';
      }
      return '<span class="theme-option-label" style="--theme-option-color:' + color + '">' + getThemeOptionText(themeValue) + '</span>';
    }

    function updateThemeSelectButton() {
      if (!themeSelectButton) return;
      const value = themeSelect.value || "blue";
      themeSelectButton.innerHTML = getThemeOptionMarkup(value, "button");
      themeSelectButton.style.setProperty("--theme-option-color", THEME_OPTION_COLORS[value] || "#fff");
    }

    function positionThemeSelectMenu() {
      if (!themeSelectMenu || !themeSelectButton || themeSelectMenu.hidden) return;
      const rect = themeSelectButton.getBoundingClientRect();
      themeSelectMenu.style.width = rect.width + "px";
      const menuWidth = rect.width || themeSelectMenu.offsetWidth || 190;
      const menuHeight = themeSelectMenu.offsetHeight || 540;
      const left = Math.max(8, Math.min(window.innerWidth - menuWidth - 8, rect.right - menuWidth));
      const top = Math.max(8, Math.min(window.innerHeight - menuHeight - 8, rect.bottom + 4));
      themeSelectMenu.style.left = left + "px";
      themeSelectMenu.style.top = top + "px";
    }

    function closeThemeSelectMenu() {
      if (!themeSelectMenu || !themeSelectButton) return;
      themeSelectMenu.hidden = true;
      themeSelectButton.setAttribute("aria-expanded", "false");
    }

    function renderThemeSelectMenu() {
      if (!themeSelectMenu) return;
      themeSelectMenu.innerHTML = "";
      Array.from(themeSelect.options).forEach(function(option) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "theme-select-option" + (option.value === themeSelect.value ? " active" : "");
        button.dataset.themeValue = option.value;
        button.style.setProperty("--theme-option-color", THEME_OPTION_COLORS[option.value] || "#fff");
        button.innerHTML = getThemeOptionMarkup(option.value, "menu");
        button.addEventListener("click", function() {
          const selectedValue = button.dataset.themeValue;
          const sameTheme = selectedValue === themeSelect.value;
          themeSelect.value = selectedValue;
          closeThemeSelectMenu();
          if (sameTheme) {
            const toast = getThemeToast();
            showToast(toast.text, 1100, toast.className);
          } else {
            applyTheme(selectedValue, true);
          }
        });
        themeSelectMenu.appendChild(button);
      });
    }

    function setIndicator(button, enabled) {
      button.querySelector(".indicator").className = "indicator " + (enabled ? "on" : "off");
    }

    function applyThemeTone(themeValue) {
      document.body.setAttribute("data-theme-tone", LIGHT_THEME_VALUES.has(themeValue) ? "light" : "dark");
    }

    function applyTheme(themeValue, withToast) {
      document.body.classList.remove(...ALL_THEMES);
      document.body.classList.add("theme-" + themeValue);
      themeSelect.value = themeValue;
      applyThemeTone(themeValue);
      updateThemeSelectButton();
      renderThemeSelectMenu();
      if (withToast) {
        const toast = getThemeToast();
        showToast(toast.text, 1100, toast.className);
      }
    }

    function syncThemeSelect() {
      const theme = [...document.body.classList].find(function(item) {
        return item.startsWith("theme-");
      });
      const themeValue = theme ? theme.replace("theme-", "") : "blue";
      themeSelect.value = themeValue;
      applyThemeTone(themeValue);
      updateThemeSelectButton();
      renderThemeSelectMenu();
    }

    function getThemeToast() {
      const value = themeSelect.value;
      const label = themeSelect.options[themeSelect.selectedIndex].textContent;
      if (value === "blue") return { text: "Ночной синий" };
      if (value === "yellow") return { text: "серьезно?" };
      if (value === "pink") return { text: "°❀⋆.ೃ࿔*:･Sakura･:*࿔.ೃ⋆❀°" };
      if (value === "white") return { text: "Imperial №66", className: "theme-toast-mono" };
      if (value === "lightneutral") return { text: "Imperial №9", className: "theme-toast-mono" };
      if (value === "nord") return { text: "ᚾᛟᚱᛞ" };
      return { text: label };
    }

    let themeSelectClickValue = themeSelect.value;
    themeSelect.addEventListener("mousedown", function() {
      themeSelectClickValue = themeSelect.value;
    });
    themeSelect.addEventListener("click", function() {
      window.setTimeout(function() {
        if (themeSelect.value === themeSelectClickValue) {
          const toast = getThemeToast();
          showToast(toast.text, 1100, toast.className);
        }
      }, 0);
    });
    themeSelect.addEventListener("change", function() {
      applyTheme(themeSelect.value, true);
    });
    if (themeSelectButton && themeSelectMenu) {
      themeSelectButton.addEventListener("click", function(event) {
        event.stopPropagation();
        const isOpen = !themeSelectMenu.hidden;
        if (isOpen) {
          closeThemeSelectMenu();
          return;
        }
        renderThemeSelectMenu();
        themeSelectMenu.hidden = false;
        themeSelectButton.setAttribute("aria-expanded", "true");
        positionThemeSelectMenu();
      });
      document.addEventListener("click", closeThemeSelectMenu);
      themeSelectMenu.addEventListener("click", function(event) {
        event.stopPropagation();
      });
      window.addEventListener("resize", positionThemeSelectMenu);
      window.addEventListener("scroll", positionThemeSelectMenu, true);
      themeSelectButton.addEventListener("keydown", function(event) {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        themeSelectButton.click();
      });
    }

    function updateNotesCommandMode() {
      if (!notesArea) return;
      const notesSection = document.getElementById("notesSection");
      if (notesSection) notesSection.classList.toggle("notes-command-mode", notesEnterCommandMode);
      notesArea.setAttribute("data-command-mode", notesEnterCommandMode ? "1" : "0");
    }

    function toggleNotesCommandMode() {
      notesEnterCommandMode = !notesEnterCommandMode;
      updateNotesCommandMode();
    }

    function showNotesConsole() {
      const notesSection = document.getElementById("notesSection");
      if (!notesSection || !notesArea || notesConsoleVisible) return;
      saveNotes();
      ensureConsoleHistory();
      if (commentsContainer && !commentsContainer.querySelector("#consoleOutput")) {
        showAfterburnerConsole();
      }
      notesArea.hidden = true;
      const summary = notesSection.querySelector("summary");
      if (summary) summary.textContent = "Console";
      const host = document.createElement("div");
      host.id = "notesConsoleHost";
      host.className = "notes-console-host";
      host.innerHTML = [
        '<div class="console-loading-panel">',
        '<div class="console-title">Rucash Support System</div>',
        '<div class="console-load-track"><div class="console-load-bar"></div></div>',
        '<div class="console-load-output"><div class="console-line">loading notebook console...</div></div>',
        '</div>'
      ].join("");
      notesArea.insertAdjacentElement("afterend", host);
      notesConsoleVisible = true;
      const bar = host.querySelector(".console-load-bar");
      window.setTimeout(function() { if (bar) bar.style.width = "100%"; }, 20);
      window.setTimeout(function() {
        if (!notesConsoleVisible || !host.parentNode) return;
        host.innerHTML = [
          '<div class="console-panel">',
          '<div id="consoleOutput"></div>',
          '<div class="console-input-row"><span class="console-prompt">RUCASH&gt;</span><input id="consoleInput" class="console-input" autocomplete="off" spellcheck="false"></div>',
          '</div>'
        ].join("");
        const output = host.querySelector("#consoleOutput");
        consoleHistory.forEach(function(line) {
          appendConsoleLineToOutput(output, line);
        });
        const consoleInput = host.querySelector(".console-input");
        if (consoleInput) {
          consoleInput.focus();
          consoleInput.addEventListener("keydown", function(event) {
            if (event.key !== "Enter") return;
            event.preventDefault();
            handleConsoleCommand(consoleInput.value);
            consoleInput.value = "";
          });
        }
      }, 520);
    }

    function restoreNotesConsole() {
      saveConsoleDomHistory();
      const notesSection = document.getElementById("notesSection");
      const host = document.getElementById("notesConsoleHost");
      if (host) host.remove();
      if (notesArea) notesArea.hidden = false;
      const summary = notesSection ? notesSection.querySelector("summary") : null;
      if (summary) summary.textContent = "Блокнот";
      notesConsoleVisible = false;
      if (notesArea) notesArea.focus();
    }

    function openConsoleFromNotes() {
      if (notesArea) {
        notesArea.value = "";
        saveNotes();
      }
      showNotesConsole();
    }

    function loadNotes() {
      const saved = localStorage.getItem(NOTES_KEY);
      if (saved) notesArea.value = saved;
    }

    function saveNotes() {
      localStorage.setItem(NOTES_KEY, notesArea.value);
    }

    const hebrewLetters = "אבגדהוזחטיכלמנסעפצקרשת";
    const latinLetters = "abcdefghijklmnopqrstuvwxyz";
    const cyrillicLetters = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя";
    const originalTextNodes = new Map();
    let hebrewModeEnabled = false;

    function mapAlphabetLetter(char, alphabet) {
      const lower = char.toLowerCase();
      const index = alphabet.indexOf(lower);
      if (index === -1) return char;
      return hebrewLetters[index % hebrewLetters.length];
    }

    function toHebrewSubstitution(text) {
      return String(text || "").replace(/[A-Za-z\u0410-\u042F\u0430-\u044F\u0401\u0451]/g, function(char) {
        const lower = char.toLowerCase();
        if (latinLetters.includes(lower)) return mapAlphabetLetter(char, latinLetters);
        return mapAlphabetLetter(char, cyrillicLetters);
      });
    }

    function getTranslatableTextNodes(root) {
      const walker = document.createTreeWalker(
        root,
        NodeFilter.SHOW_TEXT,
        {
          acceptNode: function(node) {
            const parent = node.parentElement;
            if (!parent) return NodeFilter.FILTER_REJECT;
            if (["SCRIPT", "STYLE", "TEXTAREA"].includes(parent.tagName)) {
              return NodeFilter.FILTER_REJECT;
            }
            return /[A-Za-z\u0410-\u042F\u0430-\u044F\u0401\u0451]/.test(node.nodeValue)
              ? NodeFilter.FILTER_ACCEPT
              : NodeFilter.FILTER_REJECT;
          }
        }
      );
      const nodes = [];
      let node;
      while ((node = walker.nextNode())) {
        nodes.push(node);
      }
      return nodes;
    }

    function setHebrewMode(enabled) {
      if (enabled) {
        getTranslatableTextNodes(document.body).forEach(function(node) {
          if (!originalTextNodes.has(node)) {
            originalTextNodes.set(node, node.nodeValue);
          }
          node.nodeValue = toHebrewSubstitution(originalTextNodes.get(node));
        });
      } else {
        originalTextNodes.forEach(function(text, node) {
          node.nodeValue = text;
        });
      }
      hebrewModeEnabled = enabled;
    }

    function toggleHebrewMode() {
      setHebrewMode(!hebrewModeEnabled);
    }

    sidebarBrand.addEventListener("dblclick", toggleHebrewMode);
    topBrand.addEventListener("dblclick", toggleHebrewMode);

    inputText.removeEventListener("input", transformDebounced);
    inputText.addEventListener("input", function() {
      saveTicketDraft();
      transformDebounced();
    });
    if (ticketLogBtn) ticketLogBtn.addEventListener("click", openTicketLogPanel);
    if (ticketLogCloseBtn) ticketLogCloseBtn.addEventListener("click", closeTicketLogPanel);
    if (ticketLogBackdrop) {
      ticketLogBackdrop.addEventListener("click", function(event) {
        if (event.target === ticketLogBackdrop) closeTicketLogPanel();
      });
    }
    document.addEventListener("keydown", function(event) {
      if (event.key === "Escape") closeTicketLogPanel();
    });

    if (commandListBtn) commandListBtn.addEventListener("click", openCommandListModal);
    if (closeCommandListBtn && commandListModal) {
      closeCommandListBtn.addEventListener("click", function() { commandListModal.hidden = true; });
      commandListModal.addEventListener("click", function(event) {
        if (event.target === commandListModal) commandListModal.hidden = true;
      });
    }
    if (notesArea) {
      notesArea.addEventListener("keydown", function(event) {
        if (!notesEnterCommandMode || event.key !== "Enter") return;
        // Console is intentionally opened only with the dedicated Console button.
      });
    }
    initializeConsoleClosedState();
    renderSupportOptions();
    syncThemeSelect();
    setIndicator(toggleTemplateExpandBtn, templateExpandAll);
    setIndicator(toggleTemplateTagsBtn, templateShowTags);
    updateStandardTemplatesButton();
    templateSearchModeLabel.textContent = templateSearchMode;
    notesArea.addEventListener("input", saveNotes);
    setInterval(saveNotes, 2000);
    loadNotes();
    loadExecutorChoice();
    updateReserveDirection();
    updateReserveOutputModeSwitch();
    updateCommandListButtonVisibility();
    updateTemplateExpandSlotVisibility();
    updateKassaUnsyncBadge();
    renderFields(currentParsed);
