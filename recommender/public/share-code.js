"use strict";

const vacancyShare = (() => {
  const PREFIX = "job.v1.";
  const FIELDS = ["role", "specialty", "rank", "posting", "template"];
  const KEY = /^[0-9a-z]{1,7}$/;

  // Use the catalog values instead of array positions so reordering does not change links.
  function key(value) {
    let hash = 2166136261;
    for (let index = 0; index < value.length; index++) {
      hash = Math.imul(hash ^ value.charCodeAt(index), 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function encode(assignment) {
    return PREFIX + [assignment.familyId, ...FIELDS.map(field => key(assignment[field]))].join(".");
  }

  function find(options, id) {
    const matches = new Set(options.filter(value => key(value) === id));
    return matches.size === 1 ? matches.values().next().value : undefined;
  }

  function decode(code, catalog) {
    if (!code.startsWith(PREFIX) || code.length > 100) return null;
    const [familyId, ...keys] = code.slice(PREFIX.length).split(".");
    if (keys.length !== FIELDS.length || keys.some(id => !KEY.test(id))) return null;
    const family = catalog.families.find(candidate => candidate.id === familyId);
    if (!family) return null;

    const values = [family.roles.map(role => role.name), family.specialties.map(specialty => specialty.name),
      catalog.ranks.map(rank => rank.name), catalog.postings.map(posting => posting.name), family.vacancies];
    const [role, specialty, rank, posting, template] = values.map((options, index) => find(options, keys[index]));
    if (!(role && specialty && rank && posting && template)) return null;
    return { familyId, role, specialty, rank, posting, template, topics: [] };
  }

  function notice(assignment) {
    return assignment.template.replace(/\{\{(role|specialty|rank|posting)\}\}/g, (_, field) => assignment[field]);
  }

  return { encode, decode, notice };
})();

if (typeof module !== "undefined") module.exports = vacancyShare;
