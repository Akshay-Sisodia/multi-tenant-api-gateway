local tenant_id = KEYS[1]
local limit = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])

local key = 'tokens:tenant:' .. tenant_id

local current = redis.call('GET', key)
if not current then
    redis.call('SET', key, limit, 'EX', ttl)
    current = limit
end

local remaining = tonumber(current)
if remaining > 0 then
    redis.call('DECR', key)
    return {1, limit, remaining - 1}
else
    return {0, limit, 0}
end
