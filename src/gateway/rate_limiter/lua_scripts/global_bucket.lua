local key = KEYS[1]
local limit = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])

local current = redis.call('GET', key)
if not current then
    redis.call('SET', key, limit, 'EX', ttl)
    current = limit
end

local remaining = tonumber(current)
if remaining > 0 then
    redis.call('DECR', key)
    return {1, limit, remaining - 1, KEYS[3] or 0}
else
    return {0, limit, 0, KEYS[3] or 0}
end
