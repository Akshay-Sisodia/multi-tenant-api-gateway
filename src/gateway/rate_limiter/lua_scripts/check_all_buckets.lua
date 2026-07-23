local global_key = 'tokens:global'
local tenant_key = 'tokens:tenant_' .. KEYS[1]
local user_key = 'tokens:user_' .. KEYS[1] .. '_' .. KEYS[2]

local global_limit = tonumber(ARGV[1])
local tenant_limit = tonumber(ARGV[2])
local user_limit = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])

local global_val = redis.call('GET', global_key)
if not global_val then
    redis.call('SET', global_key, global_limit, 'EX', ttl)
    global_val = global_limit
end

local tenant_val = redis.call('GET', tenant_key)
if not tenant_val then
    redis.call('SET', tenant_key, tenant_limit, 'EX', ttl)
    tenant_val = tenant_limit
end

local user_val = redis.call('GET', user_key)
if not user_val then
    redis.call('SET', user_key, user_limit, 'EX', ttl)
    user_val = user_limit
end

local global_ok = tonumber(global_val) > 0
local tenant_ok = tonumber(tenant_val) > 0
local user_ok = tonumber(user_val) > 0

if global_ok and tenant_ok and user_ok then
    redis.call('DECR', global_key)
    redis.call('DECR', tenant_key)
    redis.call('DECR', user_key)
    return {1, global_limit, tonumber(global_val) - 1, tenant_limit, tonumber(tenant_val) - 1, user_limit, tonumber(user_val) - 1}
else
    return {0, global_limit, tonumber(global_val), tenant_limit, tonumber(tenant_val), user_limit, tonumber(user_val)}
end
