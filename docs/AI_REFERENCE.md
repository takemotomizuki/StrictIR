# StrictIR

One line. No newlines, no comments, ASCII only.

    @db User{role:Enum[GUEST,STAFF,ADMIN]!,status:Enum[ACTIVE,SUSPENDED]!};
    @fn Login(u:User)->Res@table(u.role,u.status){
      [ADMIN,*]=>ALLOW,[ADMIN,SUSPENDED]=>ALLOW,
      [*,SUSPENDED]=>DENY(ERR_SUSPENDED),[*,ACTIVE]=>ALLOW}
    @must Login{u.status==SUSPENDED&&u.role!=ADMIN=>DENY};

`@db Name{field:Type!,...};` declares data; `!` means required.
Types: ID, Int, Str, Bool, Time, Enum[A,B].

`@fn Name(p:Type)->Ret@table(axis,...){row,...}` declares a decision.
An axis is an enum field (`u.status`) or a true/false predicate
(`o.total>o.limit`). A row is `[cell,...]=>Outcome`, optionally
`=>Outcome(DETAIL)`. A cell is an axis value, or `*` for every value.

`@must Name{cond=>Outcome,...};` is the author's rule, not yours:
`@must Login{u.status==SUSPENDED=>!ALLOW}` forbids ALLOW where it holds.
Omitting the detail matches any detail, as `*` does in a cell.
Never edit or delete an `@must`; change the table instead.

The checker enforces:
1. Every combination of axis values is covered by some row.
2. `[*,*]` is rejected: cover each axis, so every case is decided.
3. The most specific matching row wins. Row order is irrelevant.
4. Two equally specific rows with different outcomes are an error. Add a row
   for the overlap.
5. Field names and enum values must be declared.
6. Every `@must` holds for every combination.

Failure returns `{"status":"COMPILE_ERROR","error_code":...,
"details":{"missing_patterns":[...]},"fix":"..."}`. Act on `fix`.
